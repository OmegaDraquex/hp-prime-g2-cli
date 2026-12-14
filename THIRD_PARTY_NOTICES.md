# Third-Party Notices

This project incorporates code, binary template containers, and verified
platform specifications adapted from
[`JordiRigau/hp-prime-kit`](https://github.com/JordiRigau/hp-prime-kit),
which is licensed under the MIT License.

---

## JordiRigau/hp-prime-kit

Files and components adapted from `JordiRigau/hp-prime-kit`:

- `hpprime/hpprgm.py` (adapted from `hpkit/program.py`)
- `hpprime/numbers.py` (adapted from `hpkit/numbers.py`)
- `hpprime/appdir.py` (adapted from `hpkit/appdir.py`)
- `hpprime/interp.py` (adapted from `hpkit/interp.py`)
- `hpprime/compare.py` (adapted from `hpkit/compare.py`)
- `hpprime/remote.py` (adapted from `hpkit/usb.py`)
- `hpprime/lint.py` (G2/emulator static rules adapted from `hpkit/lint.py`)
- `hpprime/protocol.py` (legacy `0xFC`/`0xEC` screen and key framing adapted from `hpkit/usb.py`)
- `hpprime/templates/code.hpprgm` and `hpprime/templates/app/*` (from `templates/`)
- `tools/test_ppl_syntax.py` (G2/emulator-verified PPL compiler and runtime rules)
- `docs/HP_PRIME_PPL_AGENT_GUIDE.md` and `docs/protocol.md` (G2/emulator-verified platform facts)

```text
MIT License

Copyright (c) 2026 Jordi Rigau

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## golba98/hp-prime-emulator

Design, BCD arithmetic semantics, Pratt-parser edge cases, RGB565 screen diffing, and safe pre-overwrite backup patterns adapted from
[`golba98/hp-prime-emulator`](https://github.com/golba98/hp-prime-emulator)
(MIT License):

- `hpprime/bcd.py` (12-digit BCD real model, ±499 exponent bounds, and rounding semantics adapted from `crates/ppl-math/src/real.rs`)
- `hpprime/interp.py` (12-digit BCD arithmetic integration and Pratt-parser operator precedence / Unicode operator edge cases adapted from `crates/ppl-syntax/src/parser.rs`)
- `hpprime/compare.py` (320×240 RGB565 pixel diffing and magenta diff-highlight generation adapted from `crates/ppl-compat/src/differential/compare.rs`)
- `hpprime/backup.py` (pre-overwrite safe backup and read-back verification workflow adapted from `crates/ppl-device/src/guard.rs` and `crates/ppl-device/src/program.rs`)

```text
MIT License

Copyright (c) 2024 golba98

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## BeatSkip/PrimeDev

G2 object-type encodings, `.hpapp`/`.hpappdir` binary section codecs, and full calculator backup framing adapted from
[`BeatSkip/PrimeDev`](https://github.com/BeatSkip/PrimeDev)
(MIT License):

- `hpprime/files.py` (extended `0xF7` object type codes `0x00..0x0B`, `BASE_APPS`, `.hpapp` header/note/splitter/section binary parser & encoder adapted from `web/src/lib/hp/types.ts` and `web/src/lib/hp/appdir.ts`)
- `hpprime/backup.py` (full calculator `0xF9` backup collection and restore archive framing adapted from `web/src/lib/hp/collector.ts`)

```text
MIT License

Copyright (c) 2022 Oscar Spierings

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
