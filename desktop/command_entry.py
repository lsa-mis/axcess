"""PyInstaller entry point for the ``axcess`` command inside the desktop app.

Built beside ``axcess-server`` by ``desktop/backend.spec`` (plan step 12), as a
console program so a terminal sees what it prints. It finds the installed app
around it (``audit.installed_app``) and uses its reports.
"""

from audit.actions.command import main

if __name__ == "__main__":
    main()
