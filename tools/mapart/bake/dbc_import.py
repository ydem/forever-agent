#!/usr/bin/env python3
"""realm-truth hop 1: client WDC5 DB2 files -> world.realm_* tables.

Format ground truth (ported, not guessed):
  G:/Apps/forevercore-src/src/common/DataStores/DB2FileLoader.h   (DB2Header 31-54, DB2SectionHeader 56-67)
  G:/Apps/forevercore-src/src/common/DataStores/DB2FileLoader.cpp (LoadHeaders 1726, Load 1860,
      RecordGetVarInt/RecordGetString 798-887, sparse offsets 1436-1576)
  G:/Apps/forevercore-src/src/common/DataStores/DB2Meta.{h,cpp}   (record size / field sizes)
  G:/Apps/forevercore-src/src/server/game/DataStores/DB2Metadata.h (per-table field meta, line refs below)
  G:/Apps/forevercore-src/src/server/game/DataStores/DB2Structure.h (field names)

Usage:
  python scripts/dbc_import.py parse [--dry-run]   # parse, print counts + 5 samples, no DB writes
  python scripts/dbc_import.py import             # create + fill world.realm_* (idempotent)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import re
import hashlib
import os
import struct
import subprocess
import sys

DBC_DIR = r"D:/Games/WOW_Forever/server/data/dbc"
BUILD_FILE = os.path.join(DBC_DIR, ".client-build")
LOCALE_FILE = os.path.join(DBC_DIR, ".client-locale")
MYSQL_BIN = r"D:/Games/WOW_Forever/mysql/bin/mysql.exe"
MYSQL_DEFAULTS = r"D:/Games/WOW_Forever/config/my.ini"
DB_NAME = "world"

MAGIC = 0x35434457            # 'WDC5'  (DB2FileLoader.cpp:1755)
DUMMY_TACT = 0x5452494E49545900  # 'TRINITY' (DB2FileLoader.h:71)

COL_NONE, COL_IMMEDIATE, COL_COMMONDATA, COL_PALLET, COL_PALLETARRAY, COL_SIGNED_IMMEDIATE = range(6)

HEADER_FIELDS = [
    ("Signature", "I"), ("Version", "I"), ("Schema", "128s"),
    ("RecordCount", "I"), ("FieldCount", "I"), ("RecordSize", "I"),
    ("StringTableSize", "I"), ("TableHash", "I"), ("LayoutHash", "I"),
    ("MinId", "I"), ("MaxId", "I"), ("Locale", "I"),
    ("Flags", "H"), ("IndexField", "h"),
    ("TotalFieldCount", "I"), ("PackedDataOffset", "I"), ("ParentLookupCount", "I"),
    ("ColumnMetaSize", "I"), ("CommonDataSize", "I"), ("PalletDataSize", "I"),
    ("SectionCount", "I"),
]
HDR_FMT = "<" + "".join(t for _, t in HEADER_FIELDS)
HDR_SIZE = struct.calcsize(HDR_FMT)          # 204 (DB2Header)
SECTION_FMT = "<QIIIIIIII"
SECTION_SIZE = struct.calcsize(SECTION_FMT)  # 40 (DB2SectionHeader)
COLUMN_SIZE = 24                             # DB2ColumnMeta

TYPE_SIZE = {"FT_BYTE": 1, "FT_SHORT": 2, "FT_INT": 4, "FT_LONG": 8,
             "FT_FLOAT": 4, "FT_STRING": 4, "FT_STRING_NOT_LOCALIZED": 4}

# ---------------------------------------------------------------------------
# Table meta, copied verbatim from DB2Metadata.h (file column order, no ID column
# when IndexField == -1; (type, array_size, is_signed)).
# ---------------------------------------------------------------------------
META = {
    # DB2Metadata.h:22808 TalentMeta  (DB2Structure.h:4364 TalentEntry)
    "Talent": {"file": "Talent", "index_field": -1, "parent_field": -1, "line": 22808, "fields": [
        ("FT_STRING", 1, True), ("FT_BYTE", 1, False), ("FT_INT", 1, True), ("FT_BYTE", 1, False),
        ("FT_SHORT", 1, False), ("FT_BYTE", 1, True), ("FT_SHORT", 1, False), ("FT_INT", 1, False),
        ("FT_INT", 1, False), ("FT_INT", 1, False), ("FT_INT", 2, True), ("FT_INT", 9, False),
        ("FT_INT", 3, False), ("FT_BYTE", 3, False)]},
    # DB2Metadata.h:22840 TalentTabMeta
    "TalentTab": {"file": "TalentTab", "index_field": -1, "parent_field": -1, "line": 22840, "fields": [
        ("FT_STRING", 1, True), ("FT_STRING_NOT_LOCALIZED", 1, True), ("FT_STRING", 1, True),
        ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
        ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 2, True)]},
    # DB2Metadata.h:21652 SpellNameMeta  (DB2Structure.h:4093 SpellNameEntry)
    "SpellName": {"file": "SpellName", "index_field": -1, "parent_field": -1, "line": 21652, "fields": [
        ("FT_STRING", 1, True)]},
    # DB2Metadata.h:20537 SpellMeta -- in this 1.60 client Spell.db2 holds
    # (NameSubtext/rank, Description, AuraDescription); the spell *name* lives in SpellName.db2.
    "Spell": {"file": "Spell", "index_field": -1, "parent_field": -1, "line": 20537, "fields": [
        ("FT_STRING", 1, True), ("FT_STRING", 1, True), ("FT_STRING", 1, True)]},
    # DB2Metadata.h:19658 SkillLineAbilityMeta (DB2Structure.h:3715 SkillLineAbilityEntry)
    "SkillLineAbility": {"file": "SkillLineAbility", "index_field": 2, "parent_field": 3, "line": 19658,
                         "fields": [
        ("FT_STRING", 1, True), ("FT_STRING", 1, True), ("FT_INT", 1, True), ("FT_SHORT", 1, False),
        ("FT_INT", 1, True), ("FT_SHORT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
        ("FT_INT", 1, True), ("FT_SHORT", 1, True), ("FT_SHORT", 1, True), ("FT_INT", 1, True),
        ("FT_BYTE", 1, True), ("FT_SHORT", 1, True), ("FT_SHORT", 1, True), ("FT_SHORT", 1, True),
        ("FT_INT", 2, True), ("FT_INT", 2, True)]},
    # DB2Metadata.h SpellMiscMeta (DB2Structure.h:4071 SpellMiscEntry); field 16 SpellID is the
    # synthetic parent-index field (ParentIndexField=16, FileFieldCount=16).
    "SpellMisc": {"file": "SpellMisc", "index_field": -1, "parent_field": 16, "line": 20560, "fields": [
        ("FT_INT", 17, True), ("FT_SHORT", 1, True), ("FT_SHORT", 1, False), ("FT_SHORT", 1, False),
        ("FT_SHORT", 1, False), ("FT_SHORT", 1, False), ("FT_BYTE", 1, False), ("FT_FLOAT", 1, True),
        ("FT_FLOAT", 1, True), ("FT_FLOAT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
        ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True), ("FT_INT", 1, True),
        ("FT_INT", 1, True)]},
    # DB2Metadata.h SpellCastTimesMeta (DB2Structure.h:3839)
    "SpellCastTimes": {"file": "SpellCastTimes", "index_field": -1, "parent_field": -1, "line": 20650,
                       "fields": [("FT_INT", 1, True), ("FT_INT", 1, True)]},
    # DB2Metadata.h SpellRangeMeta (DB2Structure.h:4152)
    "SpellRange": {"file": "SpellRange", "index_field": -1, "parent_field": -1, "line": 20670, "fields": [
        ("FT_STRING", 1, True), ("FT_STRING", 1, True), ("FT_INT", 1, True),
        ("FT_FLOAT", 2, True), ("FT_FLOAT", 2, True)]},
}
# field index constants (struct order in DB2Structure.h, ID column prepended when IndexField==-1)
TALENT = dict(id=None, desc=0, tier=1, flags=2, col=3, tab=4, cls=5, spec=6, spell=7, overrides=8,
              required=9, catmask=10, ranks=11, prereq=12, prereq_rank=13)
TALENTTAB = dict(id=None, name=0, internal=1, desc=2, order=3, cls=5, icon=7)
SKILLLINEABILITY = dict(id=2, skill=3, spell=4, min_rank=5, class_mask=6, acquire=8)


# ---------------------------------------------------------------------------
# WDC5 reader
# ---------------------------------------------------------------------------
class DB2File:
    def __init__(self, path, meta_entry):
        self.path = path
        self.meta = meta_entry["fields"]
        self.meta_index_field = None if meta_entry["index_field"] == -1 else meta_entry["index_field"]
        self.raw = open(path, "rb").read()
        self.h = self._read_header()
        self.method = "sparse" if (self.h["Flags"] & 0x1) else "regular"
        self._read_sections()
        self._read_fields()
        self._read_column_meta()
        self._read_extras()
        self._read_payload()

    # -- header -------------------------------------------------------------
    def _read_header(self):
        vals = struct.unpack_from(HDR_FMT, self.raw, 0)
        h = {name: v for (name, _), v in zip(HEADER_FIELDS, vals)}
        h["Schema"] = h["Schema"].split(b"\0")[0].decode()
        if h["Signature"] != MAGIC:
            raise ValueError(f"{self.path}: bad magic {h['Signature']:#x}")
        if h["Version"] != 5:
            raise ValueError(f"{self.path}: bad version {h['Version']}")
        return h

    def _read_sections(self):
        self.sections = []
        off = HDR_SIZE
        for _ in range(self.h["SectionCount"]):
            v = struct.unpack_from(SECTION_FMT, self.raw, off)
            self.sections.append(dict(zip(
                ["TactId", "FileOffset", "RecordCount", "StringTableSize", "CatalogDataOffset",
                 "IdTableSize", "ParentLookupDataSize", "CatalogDataCount", "CopyTableCount"], v)))
            off += SECTION_SIZE
        self._pos = off

    def _read_fields(self):
        self.fields = []
        for _ in range(self.h["FieldCount"]):
            self.fields.append(struct.unpack_from("<hH", self.raw, self._pos))
            self._pos += 4

    def _read_column_meta(self):
        self.columns = []
        if self.h["ColumnMetaSize"]:
            for _ in range(self.h["TotalFieldCount"]):
                bit_off, bit_size, add_size, ctype, c1, c2, c3 = struct.unpack_from("<HHIIIIB", self.raw, self._pos)
                col = {"bit_offset": bit_off, "bit_size": bit_size, "add_size": add_size,
                       "ctype": ctype, "c_bit_offset": c1, "c2": c2, "c3": c3}
                if ctype == COL_PALLETARRAY:
                    col["array_size"] = c3
                self.columns.append(col)
                self._pos += COLUMN_SIZE

    def _read_extras(self):
        self.pallets, self.pallet_arrays, self.common = {}, {}, {}
        for i, col in enumerate(self.columns):
            if col["ctype"] == COL_PALLET:
                n = col["add_size"] // 4
                self.pallets[i] = list(struct.unpack_from("<%dI" % n, self.raw, self._pos))
                self._pos += col["add_size"]
        for i, col in enumerate(self.columns):
            if col["ctype"] == COL_PALLETARRAY:
                n = col["add_size"] // 4
                self.pallet_arrays[i] = list(struct.unpack_from("<%dI" % n, self.raw, self._pos))
                self._pos += col["add_size"]
        for i, col in enumerate(self.columns):
            if col["ctype"] == COL_COMMONDATA and col["add_size"]:
                n = col["add_size"] // 8
                self.common[i] = dict(struct.unpack_from("<II", self.raw, self._pos + k * 8) for k in range(n))
                self._pos += col["add_size"]

    @staticmethod
    def _known(tact):
        return tact == 0 or tact == DUMMY_TACT

    # -- payload ------------------------------------------------------------
    def _read_payload(self):
        # per-section encrypted id blocks (DB2FileLoader.cpp:1877-1890)
        for sec in self.sections:
            if sec["TactId"]:
                cnt = struct.unpack_from("<I", self.raw, self._pos)[0]
                self._pos += 4 + 4 * cnt
        self.encrypted_sections = []
        if self.method == "regular":
            self._read_regular()
        else:
            self._read_sparse()

    def _read_regular(self):
        rs, rc = self.h["RecordSize"], self.h["RecordCount"]
        expect = self._pos
        for si, sec in enumerate(self.sections):
            if not self._known(sec["TactId"]):
                self.encrypted_sections.append(si)
            if sec["FileOffset"] != expect:
                raise ValueError(f"{self.path}: section {si} at {sec['FileOffset']}, expected {expect}")
            expect = (sec["FileOffset"] + sec["RecordCount"] * rs + sec["StringTableSize"]
                      + sec["IdTableSize"] + sec["CopyTableCount"] * 8 + sec["ParentLookupDataSize"])
        if expect != len(self.raw):
            raise ValueError(f"{self.path}: size check {expect} != {len(self.raw)}")
        buf = bytearray(rs * rc)
        strs = bytearray()
        self.record_ids = []
        self.parent_entries = []
        ridx = 0
        for sec in self.sections:
            pos = sec["FileOffset"]
            n = sec["RecordCount"]
            if self._known(sec["TactId"]):
                buf[ridx * rs:(ridx + n) * rs] = self.raw[pos:pos + n * rs]
            p = pos + n * rs
            if self._known(sec["TactId"]):
                strs += self.raw[p:p + sec["StringTableSize"]]
            else:
                strs += b"\0" * sec["StringTableSize"]   # keeps section-relative offsets aligned
            p += sec["StringTableSize"]
            if sec["IdTableSize"]:
                if self._known(sec["TactId"]):
                    self.record_ids += list(struct.unpack_from("<%dI" % (sec["IdTableSize"] // 4), self.raw, p))
                else:
                    self.record_ids += [0] * (sec["IdTableSize"] // 4)
            p += sec["IdTableSize"] + sec["CopyTableCount"] * 8
            if self.h["ParentLookupCount"]:
                for _ in range(self.h["ParentLookupCount"]):
                    num = struct.unpack_from("<I", self.raw, p)[0]
                    p += 12
                    flat = struct.unpack_from("<%dI" % (2 * num), self.raw, p) if num else ()
                    p += 8 * num
                    self.parent_entries.append((ridx, list(zip(flat[0::2], flat[1::2]))))
            ridx += n
        self.buf = bytes(buf) + bytes(strs) + b"\0" * 8
        self.parent_map = {}
        for start, entries in self.parent_entries:
            for pid, rel in entries:
                self.parent_map[start + rel] = pid
        self.nrecords = rc

    def _read_sparse(self):
        self.catalog = []          # (abs offset, record size, id)
        for si, sec in enumerate(self.sections):
            if not self._known(sec["TactId"]):
                self.encrypted_sections.append(si)
                continue
            if not sec["CatalogDataCount"]:
                continue
            p = sec["CatalogDataOffset"]
            ids = struct.unpack_from("<%dI" % sec["CatalogDataCount"], self.raw, p)
            p += 4 * sec["CatalogDataCount"] + sec["CopyTableCount"] * 8
            for k in range(sec["CatalogDataCount"]):
                foff, rsize = struct.unpack_from("<IH", self.raw, p + k * 6)
                self.catalog.append((foff, rsize, ids[k]))
        self.nrecords = len(self.catalog)

    # -- record access ------------------------------------------------------
    def _record(self, i):
        if self.method == "regular":
            return self.buf, i * self.h["RecordSize"]
        foff, rsize, _ = self.catalog[i]
        return self.raw[foff:foff + rsize] + b"\0" * 8, 0

    def record_id(self, i):
        if self.method == "sparse":
            if self.meta_index_field is None:
                return self.catalog[i][2]
            return self.get_value(i, self.meta_index_field)
        if self.record_ids:
            return self.record_ids[i]
        return self.get_value(i, self.meta_index_field)

    def parent_id(self, i):
        return self.parent_map.get(i)

    @staticmethod
    def _packed(buf, pos, bit_width, bit_offset):
        if bit_width == 0:
            return 0
        v = struct.unpack_from("<Q", buf, pos)[0]
        bits = bit_offset & 7
        return ((v << (64 - bits - bit_width)) & 0xFFFFFFFFFFFFFFFF) >> (64 - bit_width)

    def _sparse_offset(self, buf, base, field, array_index):
        off = 0
        for f, (typ, asz, _) in enumerate(self.meta):
            for a in range(asz):
                if f == field and a == array_index:
                    return off
                if typ in ("FT_STRING", "FT_STRING_NOT_LOCALIZED"):
                    off = buf.index(b"\0", base + off) - base + 1
                else:
                    off += 4 - self.fields[f][0] // 8
        raise IndexError((field, array_index))

    def get_value(self, i, field, array_index=0):
        typ, asz, sgn = self.meta[field]
        buf, base = self._record(i)
        if self.method == "sparse":
            off = self._sparse_offset(buf, base, field, array_index)
            size = 4 - self.fields[field][0] // 8
            if typ == "FT_FLOAT":
                return struct.unpack_from("<f", buf, base + off)[0]
            raw = int.from_bytes(buf[base + off:base + off + size], "little")
            if sgn and raw & (1 << (size * 8 - 1)):
                raw -= 1 << (size * 8)
            return raw
        if field >= len(self.columns):
            return self.parent_id(i) or 0
        col = self.columns[field]
        ct = col["ctype"]
        if ct == COL_NONE:
            off = base + col["bit_offset"] // 8 + TYPE_SIZE[typ] * array_index
            if typ == "FT_FLOAT":
                return struct.unpack_from("<f", buf, off)[0]
            n = TYPE_SIZE[typ]
            raw = int.from_bytes(buf[off:off + n], "little")
            if sgn and raw & (1 << (n * 8 - 1)):
                raw -= 1 << (n * 8)
            return raw
        if ct in (COL_IMMEDIATE, COL_SIGNED_IMMEDIATE):
            v = self._packed(buf, base + col["c_bit_offset"] // 8 + self.h["PackedDataOffset"],
                             col["c2"], col["c_bit_offset"])
            if typ == "FT_FLOAT":
                return struct.unpack("<f", struct.pack("<I", v & 0xFFFFFFFF))[0]
            if (ct == COL_SIGNED_IMMEDIATE or col["c3"]) and col["c2"] and (v & (1 << (col["c2"] - 1))):
                v -= 1 << col["c2"]
            return v
        if ct == COL_COMMONDATA:
            v = self.common.get(field, {}).get(self.record_id(i), col["c2"])
        elif ct == COL_PALLET:
            idx = self._packed(buf, base + col["c_bit_offset"] // 8 + self.h["PackedDataOffset"],
                               col["c2"], col["c_bit_offset"])
            v = self.pallets[field][idx]
        elif ct == COL_PALLETARRAY:
            idx = self._packed(buf, base + col["c_bit_offset"] // 8 + self.h["PackedDataOffset"],
                               col["c2"], col["c_bit_offset"])
            v = self.pallet_arrays[field][idx * col["array_size"] + array_index]
        else:
            raise ValueError(f"compression {ct} in {self.path}")
        if typ == "FT_FLOAT":
            return struct.unpack("<f", struct.pack("<I", v & 0xFFFFFFFF))[0]
        if sgn and v & 0x80000000:
            v -= 1 << 32
        return v

    def get_string(self, i, field, array_index=0):
        typ = self.meta[field][0]
        buf, base = self._record(i)
        if self.method == "sparse":
            off = self._sparse_offset(buf, base, field, array_index)
            end = buf.index(b"\0", base + off)
            return buf[base + off:end].decode("utf-8", "replace")
        col = self.columns[field]
        ct = col["ctype"]
        if ct == COL_NONE:
            foff = col["bit_offset"] // 8 + 4 * array_index
            soff = struct.unpack_from("<I", buf, base + foff)[0]
        elif ct in (COL_IMMEDIATE, COL_SIGNED_IMMEDIATE):
            foff = col["c_bit_offset"] // 8 + self.h["PackedDataOffset"]
            soff = self._packed(buf, base + foff, col["c2"], col["c_bit_offset"])
        elif ct == COL_PALLET:
            foff = col["c_bit_offset"] // 8 + self.h["PackedDataOffset"]
            idx = self._packed(buf, base + foff, col["c2"], col["c_bit_offset"])
            soff = self.pallets[field][idx]
        elif ct == COL_COMMONDATA:
            foff = 0
            soff = self.common.get(field, {}).get(self.record_id(i), col["c2"])
        else:
            raise ValueError(f"string compression {ct} in {self.path}")
        if not soff:
            return ""
        p = base + foff + soff
        end = buf.index(b"\0", p)
        return buf[p:end].decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# loaders
# ---------------------------------------------------------------------------
def db2_path(name):
    return os.path.join(DBC_DIR, "enUS", name + ".db2")


def client_build_id():
    if not os.path.exists(BUILD_FILE):
        return 0
    txt = open(BUILD_FILE).read().strip().split()
    return int(txt[0]) if txt and txt[0].isdigit() else 0


def client_locale():
    if not os.path.exists(LOCALE_FILE):
        return "?"
    for line in open(LOCALE_FILE).read().splitlines():
        line = line.strip()
        if line.startswith("locale "):
            return line.split(None, 1)[1].strip()
    return open(LOCALE_FILE).read().strip().splitlines()[0]


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(name):
    return DB2File(db2_path(name), META[name])


def build_tables():
    """Return (tables, meta_rows). tables: name -> (columns, rows)."""
    f_tab = load("TalentTab")
    f_tal = load("Talent")
    f_name = load("SpellName")
    f_spell = load("Spell")
    f_sla = load("SkillLineAbility")
    f_misc = load("SpellMisc")
    f_cast = load("SpellCastTimes")
    f_range = load("SpellRange")

    cast_by_id = {f_cast.record_id(i): f_cast.get_value(i, 1) for i in range(f_cast.nrecords)}
    range_by_id = {f_range.record_id(i): f_range.get_value(i, 4, 0) for i in range(f_range.nrecords)}

    # spell -> (cast_ms, range_max): SpellMisc rows are per difficulty, prefer DifficultyID == 0
    misc = {}
    for i in range(f_misc.nrecords):
        spid = f_misc.get_value(i, META["SpellMisc"]["parent_field"])
        if not spid:
            continue
        diff = f_misc.get_value(i, 1)
        if spid in misc and misc[spid][2] <= diff:
            continue
        cast_ms = cast_by_id.get(f_misc.get_value(i, 2))
        range_max = range_by_id.get(f_misc.get_value(i, 5))
        misc[spid] = (cast_ms, range_max, diff)

    # ---- realm_skill_line_ability
    slas = []
    skill_of_spell = {}
    for i in range(f_sla.nrecords):
        sid = f_sla.record_id(i)
        spell = f_sla.get_value(i, SKILLLINEABILITY["spell"])
        skill = f_sla.get_value(i, SKILLLINEABILITY["skill"])
        class_mask = f_sla.get_value(i, SKILLLINEABILITY["class_mask"])
        min_rank = f_sla.get_value(i, SKILLLINEABILITY["min_rank"])
        acquire = f_sla.get_value(i, SKILLLINEABILITY["acquire"])
        slas.append((sid, spell, skill, class_mask, None, min_rank, acquire))
        if spell:
            prev = skill_of_spell.get(spell)
            if prev is None or skill < prev:
                skill_of_spell[spell] = skill

    # ---- realm_spell (union of SpellName ids and Spell.db2 ids)
    names = {}
    for i in range(f_name.nrecords):
        sid = f_name.record_id(i)
        if sid:
            names[sid] = f_name.get_string(i, 0)
    details = {}
    for i in range(f_spell.nrecords):
        sid = f_spell.record_id(i)
        if sid:
            details[sid] = (f_spell.get_string(i, 0), f_spell.get_string(i, 1), f_spell.get_string(i, 2))

    def rank_number(rank):
        if rank and re.fullmatch(r"Rank \d+", rank.strip()):
            return int(rank.split()[1])
        return None

    # ---- realm_spell_chain
    # The client carries no chain field. Two derived methods, in precedence order:
    #   1) identical SpellName name + numeric "Rank N" ordering  ('name+rank-order')
    #   2) identical Spell.db2 description + numeric "Rank N" ordering, same SkillLine
    #      when both rows have one, ranks forming a contiguous 1..n run ('desc+rank-order')
    # Everything else is a singleton. Names missing from SpellName are filled from the
    # group's one named member (this client names the base rank only).
    chain_rows = {}

    def add_group(members, method):
        members = sorted(members, key=lambda m: (m[1], m[0]))
        base = members[0][0]
        known = [names[m[0]] for m in members if names.get(m[0])]
        label = known[0] if known else None
        for pos, (sid, rnum) in enumerate(members):
            chain_rows[sid] = (sid, base, len(members), pos + 1, method)
            if not names.get(sid) and label:
                names[sid] = label

    # pass 1: name + rank
    g1 = {}
    for sid in set(names) | set(details):
        nm = names.get(sid)
        rnum = rank_number(details.get(sid, ("", "", ""))[0])
        if nm and rnum is not None:
            g1.setdefault(nm, []).append((sid, rnum))
    for nm, members in g1.items():
        if len(members) > 1 and len({r for _, r in members}) == len(members):
            add_group(members, "name+rank-order")

    # pass 2: description + rank (skill line must agree when both sides have one)
    g2 = {}
    for sid, (rank, desc, aura) in details.items():
        rnum = rank_number(rank)
        if desc and rnum is not None and sid not in chain_rows:
            g2.setdefault(desc.strip(), []).append((sid, rnum))
    for desc, members in g2.items():
        if len(members) < 2 or len({r for _, r in members}) != len(members):
            continue
        ranks = sorted(r for _, r in members)
        if ranks != list(range(1, len(ranks) + 1)):
            continue
        skills = {skill_of_spell.get(sid) for sid, _ in members} - {None}
        if len(skills) > 1:
            continue
        add_group(members, "desc+rank-order")

    spells = []
    for sid in sorted(set(names) | set(details)):
        rank, desc, aura = details.get(sid, ("", "", ""))
        cast_ms, range_max = None, None
        if sid in misc:
            cast_ms, range_max = misc[sid][0], misc[sid][1]
        spells.append((sid, names.get(sid) or None, rank or None, desc or None, aura or None,
                       None, skill_of_spell.get(sid), None, None, cast_ms,
                       range_max, "SpellName"))
    chains = [chain_rows.get(r[0], (r[0], r[0], 1, 1, "singleton")) for r in spells]

    # ---- realm_talent_tab
    tabs = []
    for i in range(f_tab.nrecords):
        tid = f_tab.record_id(i)
        tabs.append((tid, f_tab.get_string(i, TALENTTAB["name"]),
                     f_tab.get_string(i, TALENTTAB["internal"]),
                     f_tab.get_value(i, TALENTTAB["cls"]),
                     f_tab.get_value(i, TALENTTAB["order"]),
                     f_tab.get_value(i, TALENTTAB["icon"])))

    # ---- realm_talent_tree
    talents = []
    for i in range(f_tal.nrecords):
        tid = f_tal.record_id(i)
        ranks = [f_tal.get_value(i, TALENT["ranks"], k) for k in range(9)]
        prereq = [f_tal.get_value(i, TALENT["prereq"], k) for k in range(3)]
        preq_rank = [f_tal.get_value(i, TALENT["prereq_rank"], k) for k in range(3)]
        max_rank = sum(1 for r in ranks if r)
        talents.append((tid, f_tal.get_value(i, TALENT["tab"]), f_tal.get_value(i, TALENT["tier"]),
                        f_tal.get_value(i, TALENT["col"]), max_rank, *ranks, *prereq, *preq_rank,
                        f_tal.get_value(i, TALENT["flags"])))

    tables = {
        "realm_spell": (
            ["id", "name", "rank", "description", "aura_description", "spell_family", "skill_line",
             "target_type", "power_type", "cast_ms", "range_max", "src_file"],
            spells, "SpellName"),
        "realm_spell_chain": (
            ["spell_id", "base_id", "chain_len", "rank_index", "method"], chains, "SpellName"),
        "realm_skill_line_ability": (
            ["id", "spell_id", "skill_line", "class_mask", "req_level", "min_skill_line_rank",
             "acquire_method"], slas, "SkillLineAbility"),
        "realm_talent_tab": (
            ["id", "name", "internal_name", "class_mask", "order_index", "icon"], tabs, "TalentTab"),
        "realm_talent_tree": (
            ["talent_id", "tab_id", "row_index", "col_index", "max_rank"]
            + [f"spell_rank{k}" for k in range(1, 10)]
            + [f"prereq_talent{k}" for k in range(1, 4)]
            + [f"prereq_rank{k}" for k in range(1, 4)] + ["flags"], talents, "Talent"),
    }
    meta_rows = []
    for key in ["Talent", "TalentTab", "Spell", "SpellName", "SkillLineAbility",
                "SpellMisc", "SpellCastTimes", "SpellRange"]:
        path = db2_path(key)
        db2 = {"Talent": f_tal, "TalentTab": f_tab, "Spell": f_spell, "SpellName": f_name,
               "SkillLineAbility": f_sla, "SpellMisc": f_misc, "SpellCastTimes": f_cast,
               "SpellRange": f_range}[key]
        meta_rows.append((key + ".db2", file_sha256(path), db2.h["Schema"], db2.h["RecordCount"]))
    return tables, meta_rows, {"Spell": f_spell, "SpellName": f_name, "Talent": f_tal,
                               "TalentTab": f_tab, "SkillLineAbility": f_sla, "SpellMisc": f_misc,
                               "SpellCastTimes": f_cast, "SpellRange": f_range}


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------
DDL = {
    "realm_import_meta": """
CREATE TABLE IF NOT EXISTS realm_import_meta (
  source_file   VARCHAR(64)  NOT NULL,
  sha256        CHAR(64)     NOT NULL,
  build_key     VARCHAR(64)  NOT NULL,
  client_build  INT          NOT NULL,
  record_count  INT          NOT NULL,
  imported_at   DATETIME     NOT NULL,
  PRIMARY KEY (source_file)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    "realm_spell": """
CREATE TABLE IF NOT EXISTS realm_spell (
  id               INT          NOT NULL,
  name             VARCHAR(255) NULL,
  `rank`           VARCHAR(64)  NULL,
  description      TEXT         NULL,
  aura_description TEXT         NULL,
  spell_family     INT          NULL,
  skill_line       INT          NULL,
  target_type      INT          NULL,
  power_type       INT          NULL,
  cast_ms          INT          NULL,
  range_max        FLOAT        NULL,
  src_file         VARCHAR(64)  NOT NULL,
  build_key        VARCHAR(64)  NOT NULL,
  src_sha256       CHAR(64)     NOT NULL,
  imported_at      DATETIME     NOT NULL,
  PRIMARY KEY (id),
  KEY idx_realm_spell_name (name),
  KEY idx_realm_spell_skill (skill_line)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    "realm_spell_chain": """
CREATE TABLE IF NOT EXISTS realm_spell_chain (
  spell_id   INT         NOT NULL,
  base_id    INT         NOT NULL,
  chain_len  INT         NOT NULL,
  rank_index INT         NOT NULL,
  method     VARCHAR(32) NOT NULL,
  build_key  VARCHAR(64) NOT NULL,
  src_sha256 CHAR(64)    NOT NULL,
  imported_at DATETIME   NOT NULL,
  PRIMARY KEY (spell_id),
  KEY idx_realm_spell_chain_base (base_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    "realm_skill_line_ability": """
CREATE TABLE IF NOT EXISTS realm_skill_line_ability (
  id                  INT         NOT NULL,
  spell_id            INT         NOT NULL,
  skill_line          INT         NOT NULL,
  class_mask          INT         NOT NULL,
  req_level           INT         NULL,
  min_skill_line_rank INT         NULL,
  acquire_method      INT         NULL,
  build_key           VARCHAR(64) NOT NULL,
  src_sha256          CHAR(64)    NOT NULL,
  imported_at         DATETIME    NOT NULL,
  PRIMARY KEY (id),
  KEY idx_realm_sla_spell (spell_id),
  KEY idx_realm_sla_skill (skill_line)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    "realm_talent_tab": """
CREATE TABLE IF NOT EXISTS realm_talent_tab (
  id            INT         NOT NULL,
  name          VARCHAR(128) NULL,
  internal_name VARCHAR(128) NULL,
  class_mask    INT         NOT NULL,
  order_index   INT         NOT NULL,
  icon          INT         NULL,
  build_key     VARCHAR(64) NOT NULL,
  src_sha256    CHAR(64)    NOT NULL,
  imported_at   DATETIME    NOT NULL,
  PRIMARY KEY (id),
  KEY idx_realm_talent_tab_class (class_mask)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    "realm_talent_tree": """
CREATE TABLE IF NOT EXISTS realm_talent_tree (
  talent_id      INT         NOT NULL,
  tab_id         INT         NOT NULL,
  row_index      INT         NOT NULL,
  col_index      INT         NOT NULL,
  max_rank       INT         NOT NULL,
  spell_rank1    INT         NOT NULL,
  spell_rank2    INT         NOT NULL,
  spell_rank3    INT         NOT NULL,
  spell_rank4    INT         NOT NULL,
  spell_rank5    INT         NOT NULL,
  spell_rank6    INT         NOT NULL,
  spell_rank7    INT         NOT NULL,
  spell_rank8    INT         NOT NULL,
  spell_rank9    INT         NOT NULL,
  prereq_talent1 INT         NOT NULL,
  prereq_talent2 INT         NOT NULL,
  prereq_talent3 INT         NOT NULL,
  prereq_rank1   INT         NOT NULL,
  prereq_rank2   INT         NOT NULL,
  prereq_rank3   INT         NOT NULL,
  flags          INT         NOT NULL,
  build_key      VARCHAR(64) NOT NULL,
  src_sha256     CHAR(64)    NOT NULL,
  imported_at    DATETIME    NOT NULL,
  PRIMARY KEY (talent_id),
  KEY idx_realm_talent_tree_tab (tab_id, row_index, col_index)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
}


def sql_literal(v):
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v) if isinstance(v, float) else str(v)
    s = str(v).replace("\\", "\\\\").replace("'", "''").replace("\n", " ").replace("\r", " ")
    return "'" + s + "'"


def mysql_run(sql, database=DB_NAME):
    cmd = [MYSQL_BIN, f"--defaults-file={MYSQL_DEFAULTS}", "-u", "root",
           "--default-character-set=utf8mb4", "--batch"]
    if database:
        cmd += ["--database", database]
    proc = subprocess.run(cmd, input=sql.encode("utf-8"), capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"mysql failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')[:2000]}")
    return proc.stdout.decode("utf-8", "replace")


def import_all(tables, meta_rows):
    sha_of = {}
    for name, sha, key, count in meta_rows:
        sha_of[name] = sha
    build_key = meta_rows[0][2]
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    parts = ["SET NAMES utf8mb4;", "SET SESSION sql_mode='NO_AUTO_VALUE_ON_ZERO';", "START TRANSACTION;"]
    for table, ddl in DDL.items():
        parts.append(ddl + ";")
        parts.append(f"DELETE FROM `{table}`;")
    chunks = 0
    for table, (cols, rows, src) in tables.items():
        sha = sha_of[src + ".db2"]
        colsql = ", ".join(f"`{c}`" for c in cols) + ", build_key, src_sha256, imported_at"
        batch = []
        for row in rows:
            vals = [sql_literal(v) for v in row] + [sql_literal(build_key), sql_literal(sha),
                                                    sql_literal(now)]
            batch.append("(" + ",".join(vals) + ")")
            if len(batch) >= 500:
                parts.append(f"INSERT INTO `{table}` ({colsql}) VALUES " + ",".join(batch) + ";")
                chunks += 1
                batch = []
        if batch:
            parts.append(f"INSERT INTO `{table}` ({colsql}) VALUES " + ",".join(batch) + ";")
            chunks += 1
    # meta rows (one per imported file)
    mcols = "source_file, sha256, build_key, client_build, record_count, imported_at"
    vals = []
    client_build = client_build_id()
    for name, sha, key, count in meta_rows:
        vals.append("(" + ",".join([sql_literal(name), sql_literal(sha), sql_literal(key),
                                    sql_literal(client_build), sql_literal(count),
                                    sql_literal(now)]) + ")")
    parts.append(f"INSERT INTO realm_import_meta ({mcols}) VALUES " + ",".join(vals) + ";")
    parts.append("COMMIT;")
    mysql_run("\n".join(parts))
    return len(parts), chunks


def dry_run(tables, meta_rows):
    print(f"build_key {meta_rows[0][2]}  client_build {client_build_id()}  locale {client_locale()}")
    for name, sha, key, count in meta_rows:
        print(f"  file {name:22s} records={count:6d} sha256={sha}")
    print()
    for table, (cols, rows, src) in tables.items():
        print(f"{table}: {len(rows)} rows  (src {src}.db2)")
        print("  " + ", ".join(cols))
        for r in rows[:5]:
            print("  " + " | ".join("NULL" if v is None else str(v)[:40] for v in r))
        print()
    print("DB writes: skipped (dry run)")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_parse = sub.add_parser("parse")
    p_parse.add_argument("--dry-run", action="store_true")
    sub.add_parser("import")
    args = ap.parse_args(argv)
    tables, meta_rows, _ = build_tables()
    if args.cmd == "parse":
        dry_run(tables, meta_rows)
        return 0
    nparts, nchunks = import_all(tables, meta_rows)
    print(f"imported {len(tables)} tables, {sum(len(r) for _, r, _ in tables.values())} rows, "
          f"{nchunks} INSERT statements")
    return 0


if __name__ == "__main__":
    sys.exit(main())
