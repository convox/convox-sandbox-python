"""The Quick Start: create a sandbox, run a command, delete it."""

from convox_sandbox import Convox

cx = Convox()
sandbox = cx.create()
print(sandbox.process.exec("echo 'Hello, World!'").result)
sandbox.delete()
