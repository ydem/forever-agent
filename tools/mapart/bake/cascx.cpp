// cascx.cpp - extract files from a local CASC storage by FileDataID.
// Built against the CascLib vendored in G:/Apps/forevercore-src/dep/CascLib.
//
// usage: cascx.exe <storage-root> <product|-> <out-dir> <fdid> [fdid ...]
//        cascx.exe <storage-root> <product|-> <out-dir> @list.txt
//
// Writes <out-dir>/<fdid>.blp and prints one line per file:
//   OK <fdid> <bytes>
//   FAIL <fdid> <error>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#include "CascLib.h"

static int fail(const char *what, DWORD err)
{
    fprintf(stderr, "%s failed: %lu\n", what, (unsigned long)err);
    return 2;
}

static int extract_one(HANDLE hs, unsigned int fdid, const char *outdir)
{
    HANDLE hf = NULL;
    ULONGLONG size = 0;
    DWORD read = 0;
    char path[1024];
    unsigned char *buf;
    FILE *fp;

    if (!CascOpenFile(hs, CASC_FILE_DATA_ID(fdid), 0, CASC_OPEN_BY_FILEID, &hf))
    {
        printf("FAIL %u %lu\n", fdid, (unsigned long)GetCascError());
        return 1;
    }
    if (!CascGetFileSize64(hf, &size) || size == 0 || size > (ULONGLONG)128 * 1024 * 1024)
    {
        printf("FAIL %u size %llu\n", fdid, (unsigned long long)size);
        CascCloseFile(hf);
        return 1;
    }
    buf = (unsigned char *)malloc((size_t)size);
    if (!buf)
    {
        printf("FAIL %u oom\n", fdid);
        CascCloseFile(hf);
        return 1;
    }
    if (!CascReadFile(hf, buf, (DWORD)size, &read) || read != (DWORD)size)
    {
        printf("FAIL %u read %lu/%llu\n", fdid, (unsigned long)read, (unsigned long long)size);
        free(buf);
        CascCloseFile(hf);
        return 1;
    }
    snprintf(path, sizeof(path), "%s/%u.blp", outdir, fdid);
    fp = fopen(path, "wb");
    if (!fp)
    {
        printf("FAIL %u fopen %s\n", fdid, path);
        free(buf);
        CascCloseFile(hf);
        return 1;
    }
    fwrite(buf, 1, (size_t)size, fp);
    fclose(fp);
    printf("OK %u %llu\n", fdid, (unsigned long long)size);
    free(buf);
    CascCloseFile(hf);
    return 0;
}

int main(int argc, char **argv)
{
    CASC_OPEN_STORAGE_ARGS args;
    HANDLE hs = NULL;
    const char *storage, *product, *outdir;
    int i, rc = 0, n = 0;

    if (argc < 5)
    {
        fprintf(stderr, "usage: %s <storage-root> <product|-> <out-dir> <fdid|@list> [...]\n", argv[0]);
        return 1;
    }
    storage = argv[1];
    product = (strcmp(argv[2], "-") == 0) ? NULL : argv[2];
    outdir = argv[3];

    memset(&args, 0, sizeof(args));
    args.Size = sizeof(args);
    args.szLocalPath = storage;
    args.szCodeName = product;
    args.dwLocaleMask = 0;

    setvbuf(stdout, NULL, _IONBF, 0);
    setvbuf(stderr, NULL, _IONBF, 0);
    fprintf(stderr, "opening storage '%s' product '%s'...\n", storage, product ? product : "(auto)");
    if (!CascOpenStorageEx(NULL, &args, false, &hs))
        return fail("CascOpenStorageEx", GetCascError());
    fprintf(stderr, "storage open: %p\n", (void *)hs);

    for (i = 4; i < argc; i++)
    {
        if (argv[i][0] == '@')
        {
            FILE *lf = fopen(argv[i] + 1, "r");
            char line[256];
            if (!lf)
            {
                fprintf(stderr, "cannot open list %s\n", argv[i] + 1);
                rc = 1;
                continue;
            }
            while (fgets(line, sizeof(line), lf))
            {
                unsigned int fdid;
                if (sscanf(line, "%u", &fdid) == 1 && fdid)
                {
                    rc |= extract_one(hs, fdid, outdir);
                    n++;
                }
            }
            fclose(lf);
        }
        else
        {
            unsigned int fdid = (unsigned int)strtoul(argv[i], NULL, 10);
            rc |= extract_one(hs, fdid, outdir);
            n++;
        }
    }

    CascCloseStorage(hs);
    fprintf(stderr, "extracted %d requested\n", n);
    return rc ? 1 : 0;
}
