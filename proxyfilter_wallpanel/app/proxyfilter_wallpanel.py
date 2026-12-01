#!/usr/bin/env python3
"""Entry point of the add-on: python3 /app/proxyfilter_wallpanel.py --options /data/options.json

The code lives in the proxyfilter package next to this file (see proxyfilter/__init__.py).
"""

from proxyfilter.server import main

if __name__ == "__main__":
    main()
