"""The ``orbit`` command, run on the operator's laptop.

It talks to orbit-server over HTTP and holds the one thing the server never has: the
operator's signing key. Standard library only, so ``pip install`` of the base package pulls
in nothing else.

Commands and the build day each one arrives on are listed in orbit.cli.main.
"""
