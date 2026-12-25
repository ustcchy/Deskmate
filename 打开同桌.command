#!/bin/zsh -f
exec /usr/bin/python3 -I "${0:A:h}/src/releases.py" open
