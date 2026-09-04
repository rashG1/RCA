"""Allow ``python -m rca`` as well as the installed ``rca`` command."""

from .interfaces.cli import main

if __name__ == "__main__":
    main()
