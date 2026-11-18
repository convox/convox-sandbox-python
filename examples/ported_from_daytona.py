"""A typical Daytona script after the rename. Only the import and the class names changed."""

from convox_sandbox import CodeRunParams, Convox, ConvoxConfig, CreateSandboxFromImageParams, Resources

cx = Convox(ConvoxConfig())  # was: Daytona(DaytonaConfig())
params = CreateSandboxFromImageParams(
    image="python:3.12-slim-bookworm",
    resources=Resources(cpu=1, memory=1, disk=3),
    labels={"example": "ported"},
    auto_stop_interval=5,
)
with cx.create(params) as sandbox:
    sandbox.fs.upload_file(b"import sys\nprint('args:', sys.argv[1:])\n", "/tmp/hello.py")
    print(sandbox.process.exec("python /tmp/hello.py a b").result)
    print(sandbox.process.code_run("print(sum(range(10)))", params=CodeRunParams(argv=[])).artifacts)
    for entry in sandbox.fs.list_files("/tmp"):
        print(entry.name, entry.size)
