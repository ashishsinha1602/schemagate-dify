"""Package the plugin as schemagate-<version>.difypkg (a zip of the runtime files)."""
import pathlib, re, zipfile
root = pathlib.Path(__file__).parent
version = re.search(r"^version: (\S+)", (root / "manifest.yaml").read_text("utf8"), re.M)[1]
FILES = ["manifest.yaml", "main.py", "database.py", "requirements.txt", "README.md", "PRIVACY.md", "LICENSE",
         "_assets/icon.png", "provider/schemagate.yaml", "provider/schemagate.py", "tools/select_tables.yaml",
         "tools/select_tables.py", "tools/run_query.yaml", "tools/run_query.py"]
code = {p.relative_to(root).as_posix() for d in ("provider", "tools", "_assets") for p in (root / d).iterdir() if p.is_file()}
assert code <= set(FILES), f"not packaged: {code - set(FILES)}"
out = root / "dist" / f"schemagate-{version}.difypkg"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for f in FILES:
        data = (root / f).read_bytes()
        z.writestr(zipfile.ZipInfo(f, (2026, 12, 12, 0, 0, 0)), data if f.endswith("png") else data.replace(b"\r\n", b"\n"), zipfile.ZIP_DEFLATED)
print(out, out.stat().st_size)
