"""
Synthetic PE files for the test-suite.

These are inert containers — valid headers, an export table and (optionally) a
version resource, but no code and no entry point. They are parsed, never run.
They let the tests stage "a game that requests SDK 618 with a 1.618.1 runtime"
in a temp folder without needing (or touching) a real game.
"""

import os
import struct

FILE_ALIGN = 0x200
SECT_ALIGN = 0x1000
HEADERS = 0x400
RAW = 0x400                 # raw bytes per section


def _version_resource(fv, sec_va, is_dll):
    """A minimal .rsrc: RT_VERSION / 1 / 0x409 -> VS_VERSIONINFO."""
    a, b, c, d = fv
    fixed = struct.pack(
        "<13I", 0xFEEF04BD, 0x00010000, (a << 16) | b, (c << 16) | d,
        (a << 16) | b, (c << 16) | d, 0x3F, 0, 0x40004, 2 if is_dll else 1,
        0, 0, 0)
    key = "VS_VERSION_INFO\0".encode("utf-16-le")
    head_len = 6 + len(key)
    pad = (4 - head_len % 4) % 4
    total = head_len + pad + len(fixed)
    vs = struct.pack("<HHH", total, len(fixed), 0) + key + b"\0" * pad + fixed

    def directory(entry_id, target, is_dir):
        return (struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1)
                + struct.pack("<II", entry_id,
                              (0x80000000 | target) if is_dir else target))

    data_off = 0x60
    blob = bytearray(RAW)
    blob[0x00:0x18] = directory(16, 0x18, True)       # type  RT_VERSION
    blob[0x18:0x30] = directory(1, 0x30, True)        # name  1
    blob[0x30:0x48] = directory(0x409, 0x48, False)   # lang  en-US
    blob[0x48:0x58] = struct.pack("<IIII", sec_va + data_off, len(vs), 0, 0)
    blob[data_off:data_off + len(vs)] = vs
    return bytes(blob), len(vs) + data_off


def build_pe(path, *, machine=0x8664, pe64=True, dll=False, declared=None,
             sdk_path=None, path_style="pointer",
             sections=(".text", ".rdata", ".data"), file_version=None,
             salt=b""):
    """Write a synthetic PE.

    declared      exported D3D12SDKVersion (None = export nothing)
    sdk_path      exported D3D12SDKPath string (exes only)
    path_style    "pointer" (documented `const char*`), "inline" (char array),
                  or "garbage" (pointer to undecodable bytes — what a protected
                  executable looks like on disk)
    file_version  (1, 618, 5, 0) -> adds a version resource
    salt          extra bytes so two files with the same metadata hash differently
    """
    sections = list(sections)
    if file_version and ".rsrc" not in sections:
        sections.append(".rsrc")
    exp_idx = sections.index(".rdata") if ".rdata" in sections else 0
    image_base = (0x180000000 if dll else 0x140000000) if pe64 else 0x10000000
    sec_va = [SECT_ALIGN * (i + 1) for i in range(len(sections))]
    raws = [bytearray(RAW) for _ in sections]

    export_dir = (0, 0)
    if declared is not None:
        base = sec_va[exp_idx]
        blob = raws[exp_idx]
        names = ["D3D12SDKVersion"]
        if sdk_path is not None:
            names.append("D3D12SDKPath")
        names.sort()
        o_funcs, o_names, o_ords, o_str, o_data = 0x40, 0x60, 0x80, 0xA0, 0x180
        modname = (os.path.basename(path)).encode("ascii", "replace") + b"\0"
        blob[o_str:o_str + len(modname)] = modname
        cur = o_str + len(modname)
        name_rvas = {}
        for n in names:
            b = n.encode() + b"\0"
            blob[cur:cur + len(b)] = b
            name_rvas[n] = base + cur
            cur += len(b)

        data_rva = {}
        struct.pack_into("<I", blob, o_data, declared)
        data_rva["D3D12SDKVersion"] = base + o_data
        if sdk_path is not None:
            ptr_off, str_off = o_data + 8, o_data + 0x10
            if path_style == "garbage":
                raw = bytes(range(0x80, 0x80 + 40)) + b"\0"
            else:
                raw = sdk_path.encode("utf-8") + b"\0"
            if path_style == "inline":
                blob[ptr_off:ptr_off + len(raw)] = raw
            else:
                blob[str_off:str_off + len(raw)] = raw
                struct.pack_into("<Q" if pe64 else "<I", blob, ptr_off,
                                 image_base + base + str_off)
            data_rva["D3D12SDKPath"] = base + ptr_off

        for i, n in enumerate(names):
            struct.pack_into("<I", blob, o_funcs + i * 4, data_rva[n])
            struct.pack_into("<I", blob, o_names + i * 4, name_rvas[n])
            struct.pack_into("<H", blob, o_ords + i * 2, i)
        struct.pack_into("<IIHHIIIIIII", blob, 0, 0, 0, 0, 0, base + o_str, 1,
                         len(names), len(names), base + o_funcs,
                         base + o_names, base + o_ords)
        export_dir = (base, 0x180)

    if salt:
        raws[0][0x200:0x200 + len(salt)] = salt[:0x200]

    rsrc_dir = (0, 0)
    if file_version:
        ri = sections.index(".rsrc")
        blob, size = _version_resource(file_version, sec_va[ri], dll)
        raws[ri] = bytearray(blob)
        rsrc_dir = (sec_va[ri], size)

    size_of_image = SECT_ALIGN * (len(sections) + 1)
    opt_size = 240 if pe64 else 224
    chars = 0x0022 | (0x2000 if dll else 0) | (0 if pe64 else 0x0100)

    out = bytearray(HEADERS)
    out[0:2] = b"MZ"
    struct.pack_into("<I", out, 0x3C, 0x80)
    out[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", out, 0x84, machine, len(sections), 0, 0, 0,
                     opt_size, chars)
    opt = 0x98
    if pe64:
        struct.pack_into("<HBBIIIII", out, opt, 0x20B, 14, 0, RAW, RAW, 0, 0,
                         SECT_ALIGN)
        struct.pack_into("<QII", out, opt + 24, image_base, SECT_ALIGN, FILE_ALIGN)
        struct.pack_into("<HHHHHHI", out, opt + 40, 6, 0, 0, 0, 6, 0, 0)
        struct.pack_into("<IIIHH", out, opt + 56, size_of_image, HEADERS, 0, 3,
                         0x8160)
        struct.pack_into("<QQQQ", out, opt + 72, 0x100000, 0x1000, 0x100000, 0x1000)
        struct.pack_into("<II", out, opt + 104, 0, 16)
        dd = opt + 112
    else:
        struct.pack_into("<HBBIIIIII", out, opt, 0x10B, 14, 0, RAW, RAW, 0, 0,
                         SECT_ALIGN, SECT_ALIGN)
        struct.pack_into("<III", out, opt + 28, image_base, SECT_ALIGN, FILE_ALIGN)
        struct.pack_into("<HHHHHHI", out, opt + 40, 6, 0, 0, 0, 6, 0, 0)
        struct.pack_into("<IIIHH", out, opt + 56, size_of_image, HEADERS, 0, 3,
                         0x8140)
        struct.pack_into("<IIII", out, opt + 72, 0x100000, 0x1000, 0x100000, 0x1000)
        struct.pack_into("<II", out, opt + 88, 0, 16)
        dd = opt + 96
    struct.pack_into("<II", out, dd + 0, *export_dir)
    struct.pack_into("<II", out, dd + 16, *rsrc_dir)

    sh = opt + opt_size
    flags = {".text": 0x60000020, ".data": 0xC0000040}
    for i, name in enumerate(sections):
        s = sh + i * 40
        out[s:s + 8] = name.encode("ascii")[:8].ljust(8, b"\0")
        struct.pack_into("<IIII", out, s + 8, RAW, sec_va[i], RAW,
                         HEADERS + i * RAW)
        struct.pack_into("<I", out, s + 36, flags.get(name, 0x40000040))

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(out)
        for r in raws:
            f.write(r)
    return path


def make_core(path, line, patch=0, machine=0x8664, salt=b""):
    """A stand-in D3D12Core.dll declaring SDK `line`, build 1.<line>.<patch>."""
    return build_pe(path, machine=machine, dll=True, declared=line,
                    file_version=(1, line, patch, 0),
                    salt=salt or f"core-{line}-{patch}-{machine}".encode())


def make_layers(path, line, patch=0, machine=0x8664):
    """A stand-in d3d12SDKLayers.dll (no SDK export — version resource only)."""
    return build_pe(path, machine=machine, dll=True, declared=None,
                    file_version=(1, line, patch, 0),
                    salt=f"layers-{line}-{patch}-{machine}".encode())


def make_game_exe(path, line, sdk_path=".\\D3D12\\", machine=0x8664, **kw):
    return build_pe(path, machine=machine, declared=line, sdk_path=sdk_path, **kw)
