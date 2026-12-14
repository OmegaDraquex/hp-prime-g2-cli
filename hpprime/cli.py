"""Command-line interface for communicating with the HP Prime G2 over USB HID."""

from __future__ import annotations

from pathlib import Path
import sys
import time

import click

from hpprime import appdir, compare, doctor, hpprgm, interp, lint, numbers, remote
from hpprime.files import TYPE_PROGRAM, decode_ppl_source
from hpprime.protocol import HPPrimeG2


def _read_source_file(path: Path) -> str:
    if path.suffix.lower() == ".hpprgm":
        try:
            text, _, _, _ = hpprgm.read(path.read_bytes())
            return text
        except hpprgm.UnexpectedFormat as exc:
            raise click.ClickException(f"Could not read {path}: {exc}") from exc
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _normalize_source(text: str) -> str:
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


@click.group()
def main() -> None:
    """Send and inspect HP Prime G2 programs over USB HID without Connectivity Kit."""


@main.command()
def info() -> None:
    """Show connected HP Prime G2 hardware and firmware metadata."""
    try:
        with HPPrimeG2() as calc:
            dev = calc.get_info()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo("Model:            HP Prime G2 (VID=0x03F0, PID=0x2441)")
    click.echo(f"Firmware:         {dev.firmware_version}")
    click.echo(f"Build:            {dev.build_number}")
    click.echo(f"Serial:           {dev.serial_number}")
    click.echo(f"Device ID:        {dev.device_id}")
    click.echo(f"Protocol Version: {dev.protocol_version}")


@main.command("list")
@click.option("--all", "show_all", is_flag=True, help="Show all object types, not only PPL programs.")
def list_cmd(show_all: bool) -> None:
    """List PPL programs (or all objects) currently on the calculator."""
    try:
        with HPPrimeG2() as calc:
            calc.connect()
            objects = calc.list_objects()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    if not show_all:
        objects = [obj for obj in objects if obj.file_type == TYPE_PROGRAM]

    if not objects:
        click.echo("No matching objects found.")
        return

    name_w = max(4, max(len(obj.name) for obj in objects))
    type_w = max(4, max(len(obj.type_name) for obj in objects))
    click.echo(f"{'Name':<{name_w}}  {'Type':<{type_w}}  {'Bytes':>7}  {'CRC':<4}  Mode")
    click.echo(f"{'-' * name_w}  {'-' * type_w}  {'-' * 7}  {'-' * 4}  ----")
    for obj in objects:
        crc_str = "OK" if obj.crc_ok else "FAIL"
        mode_str = "zlib" if obj.compressed else "raw"
        click.echo(
            f"{obj.name:<{name_w}}  {obj.type_name:<{type_w}}  {len(obj.raw):7d}  {crc_str:<4}  {mode_str}"
        )


@main.command()
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--name", "prog_name", default=None, help="Program name on calculator (defaults to file stem).")
@click.option(
    "--compress/--no-compress",
    default=None,
    help="Force zlib compression on or off (default: auto when payload > 800 bytes).",
)
@click.option("--verify", is_flag=True, help="Read back from calculator via 0xF9 to verify transfer.")
@click.option("--lint", "run_lint", is_flag=True, help="Run the static PPL linter before sending; abort on errors.")
def send(
    filepath: Path,
    prog_name: str | None,
    compress: bool | None,
    verify: bool,
    run_lint: bool,
) -> None:
    """Send a PPL source file to the HP Prime G2."""
    name = prog_name or filepath.stem
    try:
        source = _read_source_file(filepath)
    except UnicodeDecodeError as exc:
        raise click.ClickException(f"Could not decode {filepath}: {exc}") from exc

    if run_lint:
        errs, warns = lint.validate_ppl(source)
        for w in warns:
            click.echo(f"{filepath.name}: WARN: {w}", err=True)
        for e in errs:
            click.echo(f"{filepath.name}: ERROR: {e}", err=True)
        if errs:
            raise click.ClickException(
                f"Lint failed with {len(errs)} error(s); nothing sent."
            )

    try:
        with HPPrimeG2() as calc:
            calc.connect()
            calc.send_ppl(name, source, compress=compress)
            if verify:
                objects = calc.list_objects()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(f"Sent program {name!r} ({len(source)} chars) from {filepath}.")
    if verify:
        matches = [o for o in objects if o.file_type == TYPE_PROGRAM and o.name == name]
        if not matches:
            raise click.ClickException(f"Verification failed: {name!r} not returned by calculator.")
        pulled = decode_ppl_source(matches[-1])
        expected = _normalize_source(source)
        if pulled != expected:
            raise click.ClickException(
                f"Verification failed: content mismatch for {name!r} "
                f"(sent {len(expected)} chars, read back {len(pulled)} chars)."
            )
        click.echo(f"Verified {name!r} on calculator (CRC={'OK' if matches[-1].crc_ok else 'FAIL'}).")


@main.command()
@click.argument("name")
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
def pull(name: str, out_path: Path | None) -> None:
    """Pull a PPL program from the calculator to stdout or a file."""
    try:
        with HPPrimeG2() as calc:
            calc.connect()
            objects = calc.list_objects()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    matches = [o for o in objects if o.file_type == TYPE_PROGRAM and o.name == name]
    if not matches:
        available = ", ".join(o.name for o in objects if o.file_type == TYPE_PROGRAM) or "(none)"
        raise click.ClickException(f"Program {name!r} not found. Available: {available}")

    source = decode_ppl_source(matches[-1])
    if out_path is not None:
        out_path.write_text(source, encoding="utf-8")
        click.echo(f"Saved {name!r} ({len(source)} chars) to {out_path}.")
    else:
        sys.stdout.write(source)
        if source and not source.endswith("\n"):
            sys.stdout.write("\n")


@main.command()
@click.argument("names", nargs=-1, required=True)
@click.option("--verify", is_flag=True, help="Read back object list via 0xF9 to confirm deletion.")
def delete(names: tuple[str, ...], verify: bool) -> None:
    """Delete one or more PPL programs from the calculator."""
    try:
        with HPPrimeG2() as calc:
            calc.connect()
            for name in names:
                calc.delete_ppl(name)
                click.echo(f"Deleted program {name!r}.")
            if verify:
                objects = calc.list_objects()
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc

    if verify:
        remaining = {o.name for o in objects if o.file_type == TYPE_PROGRAM}
        still_present = [n for n in names if n in remaining]
        if still_present:
            raise click.ClickException(
                f"Verification failed: still present on calculator: {', '.join(still_present)}"
            )
        click.echo(f"Verified deletion of {', '.join(repr(n) for n in names)}.")


# ------------------------------------------------------------------
# USB remote control: screen, press, type
# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
# ------------------------------------------------------------------


@main.command()
@click.option(
    "-o",
    "--output",
    "out_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=Path("screen.png"),
    show_default=True,
    help="Output PNG file path.",
)
def screen(out_path: Path) -> None:
    """Capture the connected HP Prime G2 screen as an RGB PNG."""
    try:
        started = time.monotonic()
        with HPPrimeG2() as calc:
            calc.get_info()
            width, height, png_bytes = calc.capture_screen_png()
        out_path.write_bytes(png_bytes)
        took = time.monotonic() - started
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{out_path}: {width}x{height}, {took:.1f} s")


@main.command()
@click.argument("keys", nargs=-1)
@click.option("--list", "list_keys", is_flag=True, help="List all key names and codes (0..50).")
def press(keys: tuple[str, ...], list_keys: bool) -> None:
    """Press one or more keys on the connected HP Prime G2."""
    if list_keys:
        for name, code in remote.KEYS.items():
            click.echo(f"{code:2d}  {name}")
        return
    if not keys:
        raise click.UsageError("Provide one or more key names/codes, or pass --list.")
    try:
        [remote.key_code(k) for k in keys]
        started = time.monotonic()
        with HPPrimeG2() as calc:
            calc.get_info()
            calc.press_keys(keys)
        took = time.monotonic() - started
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Sent {len(keys)} key(s) in {took:.1f} s: {' '.join(keys)}")


@main.command("type")
@click.argument("text")
@click.option("--enter", is_flag=True, help="Press Enter after typing TEXT.")
def type_cmd(text: str, enter: bool) -> None:
    """Type ASCII letters and digits on the connected HP Prime G2."""
    try:
        planned = remote.keys_for_text(text)
        if enter:
            planned.append("enter")
        started = time.monotonic()
        with HPPrimeG2() as calc:
            calc.get_info()
            sent = calc.type_text(text, press_enter=enter)
        took = time.monotonic() - started
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    suffix = " and Enter" if enter else ""
    click.echo(f"Typed {text}{suffix}: {len(sent)} key(s) in {took:.1f} s")


# ------------------------------------------------------------------
# PC-side PPL interpreter & comparison
# ------------------------------------------------------------------


@main.command()
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--call", "calls", multiple=True, help="PPL expression/call to evaluate (repeatable).")
def run(files: tuple[Path, ...], calls: tuple[str, ...]) -> None:
    """Load and run PPL (.ppl/.txt/.hpprgm) files on the PC interpreter."""
    machine = interp.Machine()
    for path in files:
        try:
            machine.load_file(path)
        except (interp.PPLError, interp.Unsupported, hpprgm.UnexpectedFormat) as exc:
            raise click.ClickException(f"{path.name}: {exc}") from exc
        click.echo(f"loaded {path.name}")
    click.echo(f"  {len(machine.funcs)} function(s), {len(machine.globals_)} global(s)")
    for expr in calls:
        try:
            res = interp.evaluate_expression(machine, expr)
        except (interp.PPLError, interp.Unsupported) as exc:
            raise click.ClickException(f"{expr} -> ERROR: {exc}") from exc
        click.echo(f"{expr} -> {interp.format_value(res)}")


@main.command("compare")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--call", "calls", multiple=True, required=True, help="PPL expression/call to compare (repeatable).")
@click.option("--generate-harness", is_flag=True, help="Write an HPKCMP comparison program (.ppl or .hpprgm).")
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Output file for --generate-harness.")
@click.option("--mat-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Compare PC answers against an exported M<mat>.hpmat file.")
@click.option("--mat", type=int, default=9, show_default=True, help="Matrix register index 0..9 used by HPKCMP.")
@click.option("--tol", type=float, default=1e-9, show_default=True, help="Relative tolerance for numeric agreement.")
def compare_cmd(
    files: tuple[Path, ...],
    calls: tuple[str, ...],
    generate_harness: bool,
    out_path: Path | None,
    mat_file: Path | None,
    mat: int,
    tol: float,
) -> None:
    """Generate a calculator test harness or compare PC answers with an .hpmat file."""
    if not generate_harness and mat_file is None:
        raise click.ClickException(
            "Specify --generate-harness -o FILE (to build HPKCMP) and/or --mat-file M9.hpmat (to compare results)."
        )

    if generate_harness:
        try:
            source = compare.program_source(files, calls, mat=mat)
        except (compare.CompareError, hpprgm.UnexpectedFormat, OSError) as exc:
            raise click.ClickException(str(exc)) from exc
        dest = out_path or Path(f"{compare.NAME}.ppl")
        if dest.suffix.lower() == ".hpprgm":
            tpl = hpprgm.default_template_bytes()
            dest.write_bytes(hpprgm.write(tpl, hpprgm.normalize_source(source)))
        else:
            dest.write_text(source, encoding="utf-8")
        click.echo(f"Wrote comparison harness {dest} ({len(calls)} call(s), M{mat}).")

    if mat_file is not None:
        try:
            pc_results = compare.here(files, calls)
            calc_results = compare.read_mat_results(mat_file, calls, mat=mat)
            rows = compare.verdicts(pc_results, calc_results, tol=tol)
            report_text, bad = compare.format_report(rows)
        except (compare.CompareError, numbers.UnexpectedFormat, OSError) as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(report_text)
        if bad:
            sys.exit(1)


# ------------------------------------------------------------------
# Grouped binary format commands: prgm, app, matrix
# ------------------------------------------------------------------


@main.group()
def prgm() -> None:
    """Read, write, and verify .hpprgm binary containers."""


@prgm.command("read")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
def prgm_read(filepath: Path, out_path: Path | None) -> None:
    """Extract PPL source from a .hpprgm file."""
    try:
        data = filepath.read_bytes()
        txt, _lens, start, _end = hpprgm.read(data)
    except hpprgm.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc

    if out_path is not None:
        out_path.write_text(txt, encoding="utf-8", newline="\n")
        click.echo(f"{filepath.name}: {len(data)} bytes, source {len(txt)} chars -> {out_path}")
    else:
        sys.stdout.write(txt)
        if txt and not txt.endswith("\n"):
            sys.stdout.write("\n")


@prgm.command("write")
@click.argument("source_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Destination .hpprgm path.")
@click.option("-t", "--template", "template_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Custom .hpprgm template.")
@click.option("--force", is_flag=True, help="Allow overwriting a template that carries a compiled block.")
def prgm_write(
    source_path: Path,
    out_path: Path,
    template_path: Path | None,
    force: bool,
) -> None:
    """Package a PPL source file into a .hpprgm container."""
    try:
        tpl = template_path.read_bytes() if template_path else hpprgm.default_template_bytes()
        _, _, start, _ = hpprgm.read(tpl)
        if hpprgm.has_compiled_block(tpl, start) and not force:
            raise click.ClickException(
                f"Template carries a {start - hpprgm.HEADER_END}-byte compiled block; "
                "use a bare code template or pass --force."
            )
        source = hpprgm.normalize_source(_read_source_file(source_path))
        out = hpprgm.write(tpl, source)
        if hpprgm.read(out)[0] != source:
            raise click.ClickException("Round-trip verification failed after writing .hpprgm.")
        out_path.write_bytes(out)
    except hpprgm.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{source_path} -> {out_path} ({len(out)} bytes)")


@prgm.command("verify")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def prgm_verify(filepath: Path) -> None:
    """Verify .hpprgm container structure by round-tripping its source."""
    try:
        data = filepath.read_bytes()
        txt, _lens, _start, _end = hpprgm.read(data)
        rebuilt = hpprgm.write(data, txt)
    except hpprgm.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc
    if rebuilt == data:
        click.echo(f"round-trip {filepath.name}: IDENTICAL ({len(data)} bytes)")
    else:
        raise click.ClickException(
            f"round-trip {filepath.name}: DIFFERS (original {len(data)} bytes, rebuilt {len(rebuilt)} bytes)"
        )


@main.group()
def app() -> None:
    """Build and verify .hpappdir application folders."""


@app.command("build")
@click.argument("name")
@click.argument("inputs", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--icon", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional icon.png file.")
@click.option("--ppl", "is_ppl", is_flag=True, help="Build a PPL app using a PPL source input.")
@click.option("-t", "--template", "template_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Custom .hpprgm template for --ppl.")
@click.option("--base", "descriptor", default=None, help="Base descriptor: 'python', 'blank', or a custom .hpapp path.")
@click.option("-o", "--dir", "out_dir", type=click.Path(file_okay=False, path_type=Path), default=Path("."), show_default=True, help="Parent directory for <NAME>.hpappdir.")
@click.option("--allow", default="", help="Comma-separated modules allowed outside Prime MicroPython.")
@click.option("--quiet", is_flag=True, help="Suppress per-file build output.")
def app_build(
    name: str,
    inputs: tuple[Path, ...],
    icon: Path | None,
    is_ppl: bool,
    template_path: Path | None,
    descriptor: str | None,
    out_dir: Path,
    allow: str,
    quiet: bool,
) -> None:
    """Build a <NAME>.hpappdir folder from Python modules or a PPL source."""
    modules = [p for p in inputs if p.suffix.lower() == ".py"]
    ppl_sources = [p for p in inputs if p.suffix.lower() != ".py"]
    desc = descriptor or ("blank" if is_ppl else "python")
    if is_ppl and not ppl_sources:
        raise click.UsageError("--ppl requires a PPL source file among INPUTS.")

    try:
        folder = appdir.build(
            name,
            modules,
            icon=icon,
            base=out_dir,
            quiet=quiet,
            descriptor=desc,
        )
        if is_ppl:
            written = appdir.put_ppl_program(folder, name, ppl_sources[0], template=template_path)
            if not quiet:
                click.echo(f"{Path(written).name:<24} {Path(written).stat().st_size:7d} B   from {ppl_sources[0]}")
    except (appdir.AppError, hpprgm.UnexpectedFormat) as exc:
        raise click.ClickException(str(exc)) from exc

    allowed = [x.strip() for x in allow.split(",") if x.strip()]
    for mod_path, mod_name in appdir.check_imports(modules, allowed):
        click.echo(
            f"WARNING: {Path(mod_path).name} imports {mod_name!r}, which Prime MicroPython lacks."
        )
    for mod_path, line in appdir.check_mouse(modules):
        click.echo(
            f"WARNING: {Path(mod_path).name}:{line} passes raw MOUSE to Python eval; flatten in PPL first."
        )
    if not quiet:
        click.echo(f"Built {folder}")


@app.command("check")
@click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument("inputs", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--icon", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Expected icon.png file.")
@click.option("--base", "descriptor", default=None, help="Expected descriptor: 'python', 'blank', or .hpapp path.")
def app_check(
    folder: Path,
    inputs: tuple[Path, ...],
    icon: Path | None,
    descriptor: str | None,
) -> None:
    """Check an existing .hpappdir against its source files and templates."""
    modules = [p for p in inputs if p.suffix.lower() == ".py"]
    ppl_sources = [p for p in inputs if p.suffix.lower() != ".py"]
    ppl_src = ppl_sources[0] if ppl_sources else None
    try:
        issues = appdir.check(
            folder,
            modules,
            icon=icon,
            descriptor=descriptor,
            ppl_source=ppl_src,
        )
    except appdir.AppError as exc:
        raise click.ClickException(str(exc)) from exc

    for rel, why in issues:
        click.echo(f"{rel}: {why}")
    click.echo(f"{folder}: {len(issues)} difference(s)")
    if issues:
        sys.exit(1)


@main.group()
def matrix() -> None:
    """Read, write, and inspect .hpmat files and compiled symbol blocks."""


@matrix.command("read")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
def matrix_read(filepath: Path, out_path: Path | None) -> None:
    """Read an .hpmat file to stdout or CSV."""
    try:
        mat = numbers.read_hpmat(filepath.read_bytes())
    except numbers.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc

    lines = [",".join(repr(x) for x in row) for row in mat]
    if out_path is not None:
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        click.echo(f"{filepath.name}: {len(mat)} x {len(mat[0])} -> {out_path}")
    else:
        click.echo(f"{filepath.name}: {len(mat)} x {len(mat[0])}")
        for line in lines:
            click.echo(line)


@matrix.command("write")
@click.argument("csv_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Destination .hpmat path.")
def matrix_write(csv_path: Path, out_path: Path) -> None:
    """Convert a CSV/semicolon-delimited matrix file to .hpmat."""
    try:
        mat = numbers.read_csv_matrix(csv_path)
        data = numbers.write_hpmat(mat)
    except (numbers.UnexpectedFormat, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    out_path.write_bytes(data)
    click.echo(f"{csv_path} -> {out_path} ({len(mat)} x {len(mat[0])}, {len(data)} bytes)")


@matrix.command("nums")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def matrix_nums(filepath: Path) -> None:
    """Inspect matrices and globals in a .hpprgm compiled symbol block."""
    try:
        data = filepath.read_bytes()
        _, _, start, _ = hpprgm.read(data)
        if not hpprgm.has_compiled_block(data, start):
            click.echo(f"{filepath.name} carries no compiled block")
            return
        syms = numbers.symbols(data)
    except (hpprgm.UnexpectedFormat, numbers.UnexpectedFormat) as exc:
        raise click.ClickException(str(exc)) from exc

    mats = [s for s in syms if s.kind == "matrix"]
    total_nums = sum(s.rows * s.cols for s in mats)
    click.echo(
        f"{filepath.name}: {start - hpprgm.HEADER_END}-byte block, {len(syms)} symbol(s), "
        f"{len(mats)} matrix/matrices, {total_nums} numbers"
    )
    for s in syms:
        if s.kind == "matrix":
            head = ", ".join(repr(x) for x in (s.value[0][:4] if s.value else []))
            click.echo(f"  {s.name:<24} {s.rows:5d} x {s.cols:<4d}  starts with {head}")
        else:
            click.echo(f"  {s.name:<24} {s.kind}")


# ------------------------------------------------------------------
# Linting & diagnostics: lint, doctor
# ------------------------------------------------------------------


@main.command("lint")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--quiet", is_flag=True, help="Show errors only (suppress warnings).")
def lint_cmd(files: tuple[Path, ...], quiet: bool) -> None:
    """Run static HP Prime G2 PPL/CAS lint checks on .ppl, .txt, or .hpprgm files."""
    total_errors = 0
    total_warnings = 0
    for path in files:
        try:
            source = _read_source_file(path)
        except UnicodeDecodeError as exc:
            raise click.ClickException(f"Could not decode {path}: {exc}") from exc
        errs, warns = lint.validate_ppl(source)
        total_errors += len(errs)
        total_warnings += len(warns)
        for e in errs:
            click.echo(f"{path}: ERROR: {e}")
        if not quiet:
            for w in warns:
                click.echo(f"{path}: WARN: {w}")
    click.echo(f"Checked {len(files)} file(s): {total_errors} error(s), {total_warnings} warning(s).")
    if total_errors:
        sys.exit(1)


@main.command("doctor")
def doctor_cmd() -> None:
    """Check Python environment, templates, hidapi, and HP Prime G2 USB readiness."""
    results = doctor.run_checks(check_usb=True)
    text, has_failure = doctor.format_report(results)
    click.echo(text)
    if has_failure:
        sys.exit(1)
