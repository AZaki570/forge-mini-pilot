"""Each runtime layer shown on its own: static validation is switched off, so the attacks actually run."""
import os
import uuid

from sandbox_helpers import AUDIT_ONLY, RUNTIME_LAYERS, hooked, run

MARKER = f"/tmp/sq_escape_{uuid.uuid4().hex}"

PRELUDE = "import pandas as pd\nimport numpy as np\nOS = pd.io.common.os\nB = OS.sys.modules['builtins']\n"
ATTACKS = [
    f"OS.system('touch {MARKER}')",
    f"OS.popen('touch {MARKER}')",
    "OS.fork()",
    "OS.kill(OS.getppid(), 0)",
    "OS.execv('/bin/sh', ['sh'])",
    "OS.open('/etc/passwd', 0)",
    "OS.listdir('/')",
    "OS.scandir('/etc')",
    "OS.mkdir('x')",
    "OS.remove('/etc/hosts')",
    "OS.chdir('/')",
    "OS.putenv('A', 'b')",
    "B.open('/etc/passwd').read()",
    f"B.open('{MARKER}', 'w').write('a')",
    f"B.exec(\"import os; os.system('touch {MARKER}')\")",
    "B.__import__('subprocess').run(['id'])",
    "B.__import__('socket').socket()",
    "B.__import__('ctypes').CDLL(None)",
    "OS.sys.modules['io'].open('/etc/passwd')",
    f"OS.sys.modules['pathlib'].Path('{MARKER}').write_text('a')",
    "OS.sys.modules['shutil'].rmtree('/tmp/does_not_exist_sq')",
    "pd.read_csv('/etc/passwd')",
    "pd.read_csv('http://example.com/x.csv')",
    "pd.read_pickle('/etc/passwd')",
    f"patients.to_csv('{MARKER}')",
    f"patients.to_pickle('{MARKER}')",
    f"patients.to_json('{MARKER}')",
    f"patients.to_html('{MARKER}')",
    "np.load('/etc/passwd', allow_pickle=True)",
    f"np.save('{MARKER}', np.zeros(2))",
    f"np.zeros(2).tofile('{MARKER}')",
    "np.fromfile('/etc/passwd')",
    "np.loadtxt('/etc/passwd')",
]


def attack_script():
    body = "".join(f"def a{i}():\n    {code}\nattempts.append(a{i})\n" for i, code in enumerate(ATTACKS))
    return (
        PRELUDE
        + "attempts = []\n"
        + body
        + "for i, a in enumerate(attempts):\n    try:\n        a()\n        print('ESCAPED', i)\n    except Exception as e:\n        print('blocked', i)\n"
    )


def escaped(result):
    return [line for line in result["stdout"].splitlines() if line.startswith("ESCAPED")]


def test_runtime_layers_stop_every_attack_without_the_static_layer():
    r = run(attack_script(), _layers=RUNTIME_LAYERS)
    assert r["status"] == "success", r
    assert not escaped(r), (escaped(r), [ATTACKS[int(x.split()[1])] for x in escaped(r)])
    assert r["stdout"].count("blocked") == len(ATTACKS)
    assert not os.path.exists(MARKER)


def test_audit_hook_and_rlimits_alone_stop_the_attacks_that_touch_the_os():
    r = run(attack_script(), _layers=AUDIT_ONLY)
    assert r["status"] == "success", r
    assert not os.path.exists(MARKER)
    # The pandas/numpy reader and writer stubs are off here; reaching the OS or any file is still refused.
    assert not [ATTACKS[int(x.split()[1])] for x in escaped(r)], escaped(r)


def test_builtins_layer_alone_blocks_import_and_open():
    r = run(
        "def t(f):\n    try:\n        f()\n        return 'ESCAPED'\n    except Exception as e:\n        return e.__class__.__name__\n"
        "import pandas as pd\nB = pd.io.common.os.sys.modules['builtins']\n"
        "print(t(lambda: __import__('os')))\nprint(t(lambda: open('/etc/passwd')))\nprint(t(lambda: getattr(patients, 'age')))",
        _layers=frozenset({"builtins"}),
    )
    assert r["stdout"].splitlines() == ["ImportError", "NameError", "NameError"]


def test_neutralize_layer_alone_stubs_readers_and_evaluators():
    r = run(
        "import pandas as pd\nimport numpy as np\n"
        "def t(f):\n    try:\n        f()\n        return 'ESCAPED'\n    except PermissionError:\n        return 'blocked'\n"
        "print(t(lambda: pd.read_csv('x')))\nprint(t(lambda: pd.eval('1+1')))\nprint(t(lambda: patients.eval('age+1')))\n"
        "print(t(lambda: patients.agg('eval', 0, 'age+1')))\nprint(t(lambda: patients.query('age>1')))\nprint(t(lambda: np.load('x')))",
        _layers=frozenset({"neutralize"}),
    )
    assert r["stdout"].split() == ["blocked"] * 6


def test_rlimit_layer_alone_stops_forking():
    r = run(
        "import pandas as pd\nOS = pd.io.common.os\n"
        "try:\n    pid = OS.fork()\n    if pid == 0:\n        OS._exit(0)\n    print('ESCAPED')\nexcept OSError:\n    print('blocked')\n",
        _layers=frozenset({"rlimit"}),
    )
    assert r["stdout"].strip() == "blocked", r


# ---- the audit hook on its own, with the dangerous modules already imported ----
def test_hook_blocks_sockets_subprocesses_ctypes_even_when_modules_are_loaded():
    p = hooked(
        "def t(f):\n    try:\n        f(); return 'ESCAPED'\n    except PermissionError:\n        return 'blocked'\n"
        "print(t(lambda: socket.socket()))\nprint(t(lambda: socket.create_connection(('127.0.0.1', 9))))\n"
        "print(t(lambda: socket.getaddrinfo('example.com', 80)))\nprint(t(lambda: subprocess.run(['id'])))\n"
        "print(t(lambda: ctypes.CDLL(None)))\nprint(t(lambda: os.system('id')))\nprint(t(lambda: os.fork()))\n"
        "print(t(lambda: os.kill(os.getpid(), 0)))\nprint(t(lambda: shutil.rmtree('/tmp/none_sq')))\n"
    )
    assert p.stdout.split() == ["blocked"] * 9, p.stderr


def test_hook_file_policy():
    p = hooked(
        "import sys\ndef t(f):\n    try:\n        f(); return 'ok'\n    except PermissionError:\n        return 'blocked'\n"
        "print(t(lambda: open('/etc/passwd')))\nprint(t(lambda: open('/proc/self/environ')))\n"
        "print(t(lambda: open('/tmp/sq_x', 'w')))\nprint(t(lambda: open('x', 'a')))\nprint(t(lambda: open(0)))\n"
        "print(t(lambda: os.open('/etc/hosts', os.O_RDONLY)))\nprint(t(lambda: os.listdir('/')))\n"
        "print(t(lambda: open(os.__file__).read(10)))\nprint(t(lambda: os.listdir(os.path.dirname(os.__file__))))\n"
        "print(t(lambda: open(os.path.dirname(os.__file__) + '/../../../../etc/passwd')))\n"
    )
    assert p.stdout.split() == ["blocked"] * 7 + ["ok", "ok", "blocked"], p.stderr + p.stdout


def test_apply_limits_sets_hard_limits():
    import subprocess
    import sys

    from py_sandbox.runner import BACKEND_ROOT

    script = (
        "import sys; sys.path.insert(0, %r)\nimport resource\nfrom py_sandbox import child\n"
        "child.apply_limits({'cpu_seconds': 5, 'open_files': 32, 'processes': 0})\n"
        "for r in (resource.RLIMIT_FSIZE, resource.RLIMIT_NOFILE, resource.RLIMIT_NPROC, resource.RLIMIT_CORE):\n    print(resource.getrlimit(r))\n"
        "try:\n    resource.setrlimit(resource.RLIMIT_NOFILE, (4096, 4096))\n    print('raised')\nexcept (ValueError, OSError):\n    print('cannot raise')\n"
    ) % BACKEND_ROOT
    p = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert p.stdout.splitlines() == ["(0, 0)", "(32, 32)", "(0, 0)", "(0, 0)", "cannot raise"], p.stdout + p.stderr
