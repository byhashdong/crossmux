#!/usr/bin/env python3
"""Compile the fixed signature artwork PBM into drawImage's MSB-first 1bpp layout.

Design source: src/images/TerrySignature.pbm. No font, image library or network
is required to regenerate the firmware asset. Authoring reference: src/images/TerrySignature-source.png (selected concept 1).
Bit 1 is white, bit 0 is ink.
"""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def main():
    source = ROOT / 'src/images/TerrySignature.pbm'
    tokens = ' '.join(line.split('#',1)[0] for line in source.read_text().splitlines()).split()
    assert tokens.pop(0) == 'P1'
    width, height = int(tokens.pop(0)), int(tokens.pop(0))
    assert width % 8 == 0 and len(tokens) == width * height
    assert set(tokens) <= {'0','1'}
    data = [sum((1 if tokens[i + bit] == '0' else 0) << (7-bit) for bit in range(8)) for i in range(0,len(tokens),8)]
    lines = ['    '+', '.join(f'0x{b:02X}' for b in data[i:i+16])+',' for i in range(0,len(data),16)]
    text = '#pragma once\n#include <cstdint>\n\n// Generated from TerrySignature.pbm by scripts/gen_terry_signature.py.\n'
    text += f'inline constexpr int TERRY_SIGNATURE_WIDTH = {width};\ninline constexpr int TERRY_SIGNATURE_HEIGHT = {height};\n'
    text += '// clang-format off\ninline constexpr uint8_t TerrySignature[] = {\n'+'\n'.join(lines)+'\n};\n// clang-format on\n'
    (ROOT/'src/images/TerrySignature.h').write_text(text)
    print(f'Signature: {width}x{height}, {len(data)} bytes')
if __name__ == '__main__':main()
