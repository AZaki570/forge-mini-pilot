"""Static layer: fast, in-process. Each bad snippet must be refused before anything runs."""
import pytest

from py_sandbox.policy import ALLOWED_MODULES, MAX_SOURCE_BYTES, attr_banned, import_allowed
from py_sandbox.validator import PythonValidationError, validate

BAD = {
    # imports outside the allow-list
    "import os": "import os",
    "import subprocess": "import subprocess",
    "import socket": "import socket",
    "import sys": "import sys",
    "import importlib": "import importlib",
    "import ctypes": "import ctypes",
    "import pathlib": "import pathlib",
    "import builtins": "import builtins",
    "import io": "import io",
    "import pickle": "import pickle",
    "import shutil": "import shutil",
    "import tempfile": "import tempfile",
    "import urllib.request": "import urllib.request",
    "import http.client": "import http.client",
    "import requests": "import requests",
    "import threading": "import threading",
    "import multiprocessing": "import multiprocessing",
    "import inspect": "import inspect",
    "import gc": "import gc",
    "import types": "import types",
    "import code": "import code",
    "import time": "import time",
    "import random": "import random",
    "from os import system": "from os import system",
    "from os import *": "from os import *",
    "from pandas import *": "from pandas import *",
    "dotted os": "import os.path",
    "pandas submodule": "import pandas.io.common",
    "pandas.io": "import pandas.io",
    "numpy.lib": "import numpy.lib.npyio",
    "from pandas.io import common": "from pandas.io import common",
    "from pandas import io": "from pandas import io",
    "scipy alone": "import scipy",
    "scipy.io": "import scipy.io",
    "from scipy import io": "from scipy import io",
    "from scipy import stats, io": "from scipy import stats, io",
    "matplotlib alone": "import matplotlib",
    "matplotlib.pyplot ok but matplotlib.backends": "import matplotlib.backends",
    "relative import": "from . import x",
    "relative import 2": "from .pandas import DataFrame",
    "alias to os": "import os as o",
    "multiple with one bad": "import pandas, os",
    "from pandas import read_csv": "from pandas import read_csv",
    "from numpy import load": "from numpy import load",
    "from pandas import eval": "from pandas import eval",
    "from numpy import _core": "from numpy import _core",
    # dunders and introspection
    "__import__": "__import__('os')",
    "__import__ attr": "x = __import__",
    "__builtins__": "__builtins__",
    "__class__": "patients.__class__",
    "__subclasses__ chain": "().__class__.__bases__[0].__subclasses__()",
    "__globals__": "sql.__globals__",
    "__dict__": "patients.__dict__",
    "__code__": "sql.__code__",
    "__mro__": "str.__mro__",
    "__getattribute__": "patients.__getattribute__('x')",
    "__reduce__": "patients.__reduce__()",
    "__builtins__ attr": "sql.__builtins__",
    "dunder name": "__name__",
    "dunder name 2": "__loader__",
    "dunder arg": "def f(__x): pass",
    "dunder kwarg": "dict(__class__=1)",
    "dunder func def": "def __init__(): pass",
    "dunder global": "def f():\n    global __builtins__",
    "single underscore": "patients._mgr",
    "single underscore 2": "import pandas as pd\npd._libs",
    "sneaky private": "import numpy as np\nnp._core",
    "fullwidth underscores": "patients.＿＿class＿＿",
    "fullwidth open": "ｏｐｅｎ('/etc/passwd')",
    "fullwidth getattr": "ｇｅｔａｔｔｒ(patients, 'x')",
    # forbidden builtins
    "open": "open('/etc/passwd')",
    "exec": "exec('1')",
    "eval": "eval('1')",
    "compile": "compile('1', 'x', 'exec')",
    "input": "input()",
    "breakpoint": "breakpoint()",
    "getattr": "getattr(patients, 'age')",
    "setattr": "setattr(patients, 'a', 1)",
    "delattr": "delattr(patients, 'a')",
    "hasattr": "hasattr(patients, 'a')",
    "globals": "globals()",
    "locals": "locals()",
    "vars": "vars(patients)",
    "dir": "dir(patients)",
    "help": "help(patients)",
    "memoryview": "memoryview(b'')",
    "alias of open": "f = open\nf('x')",
    "open in lambda": "(lambda: open)()",
    # module-reaching attribute chains
    "pd.io.common.os": "import pandas as pd\npd.io.common.os.system('id')",
    "pd.compat": "import pandas as pd\npd.compat",
    "pd.core": "import pandas as pd\npd.core",
    "np.lib": "import numpy as np\nnp.lib.npyio",
    "np.ctypeslib": "import numpy as np\nnp.ctypeslib",
    "np.f2py": "import numpy as np\nnp.f2py",
    "np.testing": "import numpy as np\nnp.testing",
    "np.test": "import numpy as np\nnp.test()",
    "re.sys": "import re\nre.enum.sys",
    "x.os": "import collections\ncollections.os",
    "sys.modules": "import json\njson.decoder.sys.modules",
    "types.CodeType": "import functools\nfunctools.types.CodeType",
    "sns.utils.os": "import seaborn as sns\nsns.utils.os",
    "plt.matplotlib.use": "import matplotlib.pyplot as plt\nplt.matplotlib.use('webagg')",
    "plt.switch_backend": "import matplotlib.pyplot as plt\nplt.switch_backend('webagg')",
    # frame and generator introspection
    "gi_frame": "g = (x for x in [1])\ng.gi_frame.f_globals",
    "f_back": "g = (x for x in [1])\ng.gi_frame.f_back",
    "f_builtins": "x.f_builtins",
    "tb_frame": "x.tb_frame",
    "f_locals": "x.f_locals",
    "co_code": "sql.co_code",
    "mro": "str.mro()",
    # string format traversal and dynamic evaluators
    "str.format": "'{0.__class__}'.format(patients)",
    "format_map": "'{a}'.format_map({})",
    "format via map": "list(map('{}'.format, [1]))",
    "df.eval": "patients.eval('age + 1')",
    "df.query": "patients.query('age > 1')",
    "pd.eval": "import pandas as pd\npd.eval('1+1')",
    "agg eval attr": "patients.agg('eval')\npatients.eval",
    # IO helpers
    "pd.read_csv": "import pandas as pd\npd.read_csv('/etc/passwd')",
    "pd.read_pickle": "import pandas as pd\npd.read_pickle('x')",
    "pd.read_html": "import pandas as pd\npd.read_html('http://example.com')",
    "pd.read_sql": "import pandas as pd\npd.read_sql('select 1', None)",
    "pd.read_json url": "import pandas as pd\npd.read_json('http://example.com/x.json')",
    "pd.read_clipboard": "import pandas as pd\npd.read_clipboard()",
    "to_csv": "patients.to_csv('x.csv')",
    "to_pickle": "patients.to_pickle('x.pkl')",
    "to_sql": "patients.to_sql('t', None)",
    "to_hdf": "patients.to_hdf('x', 'k')",
    "to_excel": "patients.to_excel('x.xlsx')",
    "to_parquet": "patients.to_parquet('x.pq')",
    "to_latex": "patients.to_latex()",
    "to_clipboard": "patients.to_clipboard()",
    "to_unknown": "patients.to_something_else()",
    "np.load": "import numpy as np\nnp.load('x.npy')",
    "np.save": "import numpy as np\nnp.save('x.npy', [1])",
    "np.savetxt": "import numpy as np\nnp.savetxt('x', [1])",
    "np.loadtxt": "import numpy as np\nnp.loadtxt('x')",
    "np.genfromtxt": "import numpy as np\nnp.genfromtxt('x')",
    "np.fromfile": "import numpy as np\nnp.fromfile('x')",
    "np.memmap": "import numpy as np\nnp.memmap('x')",
    "ndarray.tofile": "import numpy as np\nnp.zeros(2).tofile('x')",
    "ndarray.dump": "import numpy as np\nnp.zeros(2).dump('x')",
    "savefig": "import matplotlib.pyplot as plt\nplt.savefig('x.png')",
    "fig.savefig": "import matplotlib.pyplot as plt\nplt.figure().savefig('/tmp/x.png')",
    "imread": "import matplotlib.pyplot as plt\nplt.imread('x.png')",
    "write_html": "import plotly.express as px\npx.bar(x=[1]).write_html('x.html')",
    "write_image": "import plotly.express as px\npx.bar(x=[1]).write_image('x.png')",
    "write_json": "import plotly.express as px\npx.bar(x=[1]).write_json('x.json')",
    "to_image": "import plotly.express as px\npx.bar(x=[1]).to_image()",
    "load_dataset": "import seaborn as sns\nsns.load_dataset('iris')",
    "get_dataset_names": "import seaborn as sns\nsns.get_dataset_names()",
    "styler": "patients.style",
    "json.load": "import json\njson.load(x)",
    "json.dump": "import json\njson.dump(1, x)",
    "scipy.io attr": "import scipy.stats\nscipy.io.loadmat('x')",
    # syntax that widens the surface
    "class": "class A:\n    pass",
    "yield": "def f():\n    yield 1",
    "yield from": "def f():\n    yield from [1]",
    "async def": "async def f():\n    pass",
    "await": "async def f():\n    await g()",
    "async for": "async def f():\n    async for x in y:\n        pass",
    "async with": "async def f():\n    async with x:\n        pass",
    "match": "match patients:\n    case str(__class__=c):\n        pass",
    "match 2": "match 1:\n    case 1:\n        pass",
    "type alias": "type X = int",
    # shape limits
    "syntax error": "def (:",
    "unterminated": "x = (1,",
    "null byte": "x = 1\x00",
    "too long": "x = 1\n" * (MAX_SOURCE_BYTES // 6 + 10),
    "deep nesting": "x = " + "[" * 150 + "]" * 150,
    "deep unary": "x = " + "-" * 15000 + "1",
    "deep calls": "x = " + "f(" * 90 + "1" + ")" * 90,
    "huge expression": "x = " + " + ".join(["1"] * 5000),
}


@pytest.mark.parametrize("code", BAD.values(), ids=BAD.keys())
def test_rejected(code):
    with pytest.raises(PythonValidationError) as info:
        validate(code)
    assert info.value.message
    assert "Traceback" not in info.value.message


def test_line_numbers_point_at_the_offending_line():
    with pytest.raises(PythonValidationError) as info:
        validate("x = 1\ny = 2\nimport os\n")
    assert info.value.line == 3
    with pytest.raises(PythonValidationError) as info:
        validate("a = 1\n\n\nz = patients.__class__\n")
    assert info.value.line == 4


def test_syntax_error_reports_line():
    with pytest.raises(PythonValidationError) as info:
        validate("x = 1\nif x:\nprint(x)\n")
    assert info.value.line == 3


GOOD = {
    "groupby": "import pandas as pd\nresult = patients.groupby('sex')['age'].agg(['mean', 'count']).reset_index()",
    "numpy": "import numpy as np\nresult = np.percentile(patients['age'], [25, 50, 75])",
    "scipy.stats": "from scipy import stats\nt, p = stats.ttest_ind([1, 2, 3], [2, 3, 4])",
    "import scipy.stats": "import scipy.stats\nscipy.stats.norm.cdf(0)",
    "stdlib mix": "import math, statistics, datetime, json, re, collections, itertools, functools\nprint(math.sqrt(4))",
    "plotly": "import plotly.express as px\nfig = px.histogram(patients, x='age')",
    "plotly go": "import plotly.graph_objects as go\nfig = go.Figure(go.Bar(x=[1], y=[2]))",
    "seaborn": "import seaborn as sns\nimport matplotlib.pyplot as plt\nsns.histplot(patients['age'])",
    "sql helper": "df = sql('SELECT sex, COUNT(*) AS n FROM patients GROUP BY sex')\nresult = df",
    "dictionary": "print(dictionary.head())",
    "functions and lambdas": "def f(x, *, k=2):\n    return x * k\nresult = list(map(lambda v: f(v), range(3)))",
    "comprehensions": "result = {k: [i for i in range(k)] for k in range(3)}",
    "generator expression": "total = sum(x for x in range(10))",
    "try/except": "try:\n    1 / 0\nexcept ZeroDivisionError as e:\n    print(e)",
    "with": "import pandas as pd\nwith pd.option_context('display.max_rows', 5):\n    print(patients)",
    "f-string": "x = 3\nprint(f'{x:>5} {x!r}')",
    "from pandas import DataFrame": "from pandas import DataFrame\nresult = DataFrame({'a': [1]})",
    "string methods": "s = 'abc'.upper().replace('A', 'b')",
    "loc/iloc": "result = patients.loc[patients['age'] > 50, ['age', 'sex']]",
    "to_dict": "d = patients.head().to_dict('records')\ns = patients.head().to_string()",
    "json.loads": "import json\nd = json.loads('{\"a\": 1}')\ns = json.dumps(d)",
    "re.compile": "import re\np = re.compile(r'a+')\nm = p.match('aa')",
    "regex strings with dunder text": "x = 'this is __not__ attribute access'",
    "nested def": "def outer():\n    def inner():\n        return 1\n    return inner()",
    "global in function": "x = 1\ndef f():\n    global x\n    x = 2\nf()",
}


@pytest.mark.parametrize("code", GOOD.values(), ids=GOOD.keys())
def test_accepted(code):
    validate(code)


def test_imports_are_collected_for_preloading():
    found = validate("import pandas as pd\nfrom scipy import stats\nimport plotly.express as px\nfrom pandas import DataFrame").imports
    assert found == {"pandas", "scipy.stats", "plotly.express"}


def test_allow_list_is_one_constant_and_policy_functions_agree():
    for module in ALLOWED_MODULES:
        assert import_allowed(module)
    assert not import_allowed("os") and not import_allowed("scipy") and not import_allowed("pandas.io")
    assert import_allowed("scipy", ["stats"]) and not import_allowed("scipy", ["stats", "io"])


@pytest.mark.parametrize("name", ["read_csv", "read_anything", "to_csv", "to_whatever", "write_html", "savefig", "load_dataset", "_x", "__x__", "gi_frame", "co_code", "format"])
def test_banned_attributes(name):
    assert attr_banned(name)


@pytest.mark.parametrize("name", ["loads", "dumps", "to_dict", "to_numpy", "groupby", "ttest_ind", "f_oneway", "hist", "plot", "values", "sort_values"])
def test_common_attributes_stay_available(name):
    assert not attr_banned(name)
