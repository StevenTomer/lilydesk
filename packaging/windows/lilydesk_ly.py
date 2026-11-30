# lilydesk-ly.exe: python-ly's `ly` command, for the Vim plugins' formatting
# (a console program beside lilydesk.exe, which has no console).
import sys

from ly.cli.main import main

sys.exit(main())
