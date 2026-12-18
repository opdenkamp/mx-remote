######################################################
##            MX Remote Python Interface            ##
##                                                  ##
## author: Lars Op den Kamp (lars@opdenkamp-it.nl)  ##
## copyright (c) 2021-2026 Op den Kamp IT Solutions ##
######################################################

'''Wire text: Latin-1, one byte per character.

A unit reads byte b as the character U+00bb and keeps only printable Latin-1,
0x20 to 0x7E and 0xA0 to 0xFF. A text's length on the wire is its number of
characters.'''

def printable_latin1(c:str) -> bool:
    '''Whether the character c goes out as its own byte.'''
    return ('\x20' <= c <= '\x7e') or ('\xa0' <= c <= '\xff')

def wire_text(raw:bytes) -> str:
    '''A received text: byte b as U+00bb, C1 included, up to the first NUL.'''
    return raw.split(b'\0', 1)[0].decode('latin-1')

def wire_bytes(text:str, limit:int|None=None) -> bytes:
    '''The first limit characters of text as they go out: a printable Latin-1
    character as its byte, any other as '?'.'''
    return bytes((ord(c) if printable_latin1(c) else 0x3F) for c in text[:limit])

def wire_field(text:str, size:int) -> bytes:
    '''text in a fixed-width field of size bytes: as wire_bytes() makes it,
    cut to size and padded with NUL. A text that fills the field has no
    terminator.'''
    return wire_bytes(text, size).ljust(size, b'\0')

def _utf8_at(raw:bytes, at:int) -> tuple[str, int]|None:
    '''The valid UTF-8 character of two to four bytes starting at at, and its
    size, None when none starts there.'''
    lead = raw[at]
    size = 2 if (0xC2 <= lead <= 0xDF) else 3 if (0xE0 <= lead <= 0xEF) else 4 if (0xF0 <= lead <= 0xF4) else 0
    try:
        return (raw[at:at + size].decode('utf-8'), size) if size else None
    except UnicodeDecodeError:
        return None

def mixed_text(raw:bytes, wide:bool) -> str:
    '''Text that may hold UTF-8 among Latin-1 bytes, up to the first NUL.

    A valid UTF-8 character of more than one byte is read as one character;
    with wide False, only one of C2 or C3 followed by 80 to BF is. A character
    above U+00FF reads as '?'. Every other byte reads as Latin-1.'''
    raw = raw.split(b'\0', 1)[0]
    out = []
    at = 0
    while at < len(raw):
        if (raw[at] >= 0x80) and ((char := _utf8_at(raw, at)) is not None) \
                and (wide or (char[1] == 2 and raw[at] in (0xC2, 0xC3))):
            out.append(char[0] if (ord(char[0]) <= 0xFF) else '?')
            at += char[1]
        else:
            out.append(chr(raw[at]))
            at += 1
    return ''.join(out)
