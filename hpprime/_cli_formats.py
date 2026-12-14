"""Binary container subcommand groups (`prgm`, `app`, `matrix`) for hpprime CLI."""

from __future__ import annotations

from pathlib import Path
import sys

import click

from hpprime import appdir, hpprgm, numbers
from hpprime._utils import read_source_file


@click.group()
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
        source = hpprgm.normalize_source(read_source_file(source_path))
        out = hpprgm.write(tpl, source)
        if hpprgm.read(out)[0] != source:
            raise click.ClickException("Round-trip verification failed after writing .hpprgm.")
        out_path.write_bytes(out)
    except (hpprgm.UnexpectedFormat, ValueError) as exc:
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


@click.group()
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


@click.group()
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


def register_format_commands(main_group: click.Group) -> None:
    """Attach `prgm`, `app`, and `matrix` command groups onto ``main_group``."""
    main_group.add_command(prgm)
    main_group.add_command(app)
    main_group.add_command(matrix)
