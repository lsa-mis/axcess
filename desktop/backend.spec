from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


root = Path(SPECPATH).resolve().parent
source = root / "src"
audit_source = source / "audit"

datas = [
    (str(audit_source / "db" / "migrations"), "audit/db/migrations"),
    (str(audit_source / "rules"), "audit/rules"),
    (str(audit_source / "exports" / "templates"), "audit/exports/templates"),
    (str(audit_source / "analyzer" / "vlm" / "prompts"), "audit/analyzer/vlm/prompts"),
    # The semantic checks (wording and context) read their prompts through
    # importlib resources. Missing here, every packaged scan with those
    # checks on failed with "No module named audit.analyzer.semantic.prompts"
    # (developer, 2026-11-19).
    (str(audit_source / "analyzer" / "semantic" / "prompts"), "audit/analyzer/semantic/prompts"),
    # Each browser check's facts and words, which audit/browser_checks.py reads
    # when the server starts. A new check's two files are found here by themselves.
    *(
        (str(file), f"audit/analyzer/{file.parent.name}")
        for name in ("check.json", "report.yaml")
        for file in sorted((audit_source / "analyzer").glob(f"*/{name}"))
    ),
    (str(audit_source / "suggest" / "prompts"), "audit/suggest/prompts"),
    (str(audit_source / "web" / "frontend" / "dist"), "audit/web/frontend/dist"),
    (str(audit_source / "web" / "frontend" / "public"), "audit/web/frontend/public"),
    (str(audit_source / "web" / "static"), "audit/web/static"),
    (str(audit_source / "alfa_runner"), "audit/alfa_runner"),
    # The fix brief copies the check script into every brief word for word,
    # so audit/exports/fix_brief.py reads the script's source file when it is
    # imported. PyInstaller keeps a module as compiled code only and leaves no
    # .py file on disk. Without this line, importing the FastAPI application
    # fails with FileNotFoundError and the packaged app cannot start.
    (str(audit_source / "exports" / "axcess_check.py"), "audit/exports"),
    (str(audit_source / "ai" / "catalog.json"), "audit/ai"),
]
datas += copy_metadata("yoyo-migrations")
# tldextract loads its bundled public-suffix snapshot through importlib
# resources during URL scope construction. PyInstaller's normal analysis sees
# the Python package but not this extensionless data file, so a packaged scan
# otherwise fails before its first queue job is created.
datas += collect_data_files("tldextract")

hiddenimports = collect_submodules("uvicorn") + collect_submodules("yoyo")

analysis_options = dict(
    pathex=[str(source)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "mypy", "ruff"],
    noarchive=False,
    optimize=1,
)

# The server, which the app window starts.
a = Analysis([str(root / "desktop" / "backend_entry.py")], **analysis_options)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="axcess-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
)

# The `axcess` command (plan step 12): a console program, so a terminal
# shows what it prints, in the same folder as the server. One COLLECT puts
# both in it, so they share one copy of Python and its libraries
# (audit/installed_app.py finds the app from there).
command = Analysis([str(root / "desktop" / "command_entry.py")], **analysis_options)
command_pyz = PYZ(command.pure)

command_exe = EXE(
    command_pyz,
    command.scripts,
    [],
    exclude_binaries=True,
    name="axcess",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    command_exe,
    command.binaries,
    command.datas,
    strip=False,
    upx=True,
    name="axcess-server",
)
