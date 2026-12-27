"""Controlled semantic/CLI regressions for the experimental source-review package."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
CANARY = "PRIVATE_SOURCE_CANARY"

class SourceReview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.before = self.root / (CANARY + "-before.py")
        self.after = self.root / (CANARY + "-after.py")

    def invoke(self, workflow, before, after, *, scope=True):
        self.before.write_bytes(before if isinstance(before, bytes) else before.encode())
        self.after.write_bytes(after if isinstance(after, bytes) else after.encode())
        args = [sys.executable, "-B", "-m", "coverwhy_source_review", workflow, str(self.before), str(self.after), "--json"]
        if scope:
            args.append("--same-scope")
        out = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, check=False)
        self.assertNotIn(CANARY, out.stdout + out.stderr)
        return out

    def positive(self, workflow, before, after, expected):
        proc = self.invoke(workflow, before, after)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["schema"], "coverwhy-source-review-v1")
        self.assertTrue(result["advisory_only"])
        self.assertFalse(result["scope_verified"])
        for name, count in expected.items():
            self.assertEqual(result["counts"][name], count, (workflow, result))
        negative = self.invoke(workflow, before, before)
        self.assertEqual(negative.returncode, 0, negative.stderr)
        result2 = json.loads(negative.stdout)
        self.assertEqual(result2["counts"]["changed"] + result2["counts"]["after_only"] + result2["counts"]["before_only"], 0, workflow)
        return result

    def test_callable_inventory(self):
        self.positive("callable-inventory", "def old(): pass\ndef keep(): pass", "def new(): pass\ndef keep(): pass", {"before_only":1,"after_only":1,"same":1})

    def test_parameter_contract(self):
        result = self.positive("parameter-contract", "def f(x, /, y=1): pass", "def f(x, /, y, *, z): pass", {"changed":1})
        self.assertEqual(result["rows"][0]["before"]["required_positional"], 1)
        self.assertEqual(result["rows"][0]["after"]["required_keyword_only"], 1)
        self.positive("parameter-contract", "def f(x=1): pass", "def f(x=2): pass", {"same":1,"changed":0})

    def test_default_drift(self):
        self.positive("default-drift", "def f(x='PRIVATE_SOURCE_CANARY'): pass", "def f(x='different'): pass", {"changed":1})
        self.positive("default-drift", "def f(x=1): pass", "def f(x=1): return 2", {"same":1})

    def test_annotation_drift(self):
        self.positive("annotation-drift", "def f(x: int) -> str: pass", "def f(x: str) -> str: pass", {"changed":1,"same":1})

    def test_async_contract(self):
        result = self.positive("async-contract", "def f(): pass", "async def f(): pass", {"changed":1})
        self.assertEqual(result["rows"][0]["after"]["declaration"], "async")

    def test_generator_contract(self):
        self.positive("generator-contract", "def f(): return 1", "def f(): yield 1", {"changed":1})
        self.positive("generator-contract", "def f(): return 1", "def f():\n def nested(): yield 1\n return 2", {"same":1,"changed":0})

    def test_descriptor_contract(self):
        self.positive("descriptor-contract", "class C:\n @staticmethod\n def f(x): pass", "class C:\n @classmethod\n def f(x): pass", {"changed":1})

    def test_explicit_exports(self):
        self.positive("explicit-exports", "__all__=['old','keep']", "__all__=['new','keep']", {"before_only":1,"after_only":1,"same":1})
        result = json.loads(self.invoke("explicit-exports", "__all__=['old']", "__all__=external()").stdout)
        self.assertEqual(result["status"], "limited_evidence")
        self.assertGreater(result["unresolved_after"], 0)
        for before,after in (
            ('__all__ = alias = ["a"]','__all__ = alias = ["a"]\nalias.append("PRIVATE_SOURCE_CANARY")'),
            ('__all__ = ["a"]','alias = __all__ = ["a"]'),
            ('__all__ = ["a"]','__all__ = ["a"]\nalias = __all__\nalias.append("b")'),
        ):
            uncertain=json.loads(self.invoke("explicit-exports",before,after).stdout)
            self.assertEqual(uncertain["status"],"limited_evidence")
            self.assertGreater(uncertain["unresolved_after"],0)
        self.positive("explicit-exports",'__all__: list = ["a"]','__all__: list = ["a","b"]',{"same":1,"after_only":1})

    def test_inheritance_declarations(self):
        self.positive("inheritance-declarations", "class C(A): pass", "class C(B): pass", {"changed":1})

    def test_dataclass_fields(self):
        self.positive("dataclass-fields", "@dataclass\nclass C:\n x: int = 1", "@dataclass\nclass C:\n x: str = 'SECRET'\n y: int", {"changed":1,"after_only":1})

    def test_maintainability_workflows(self):
        cases = (
            ('branch-structure', 'def f(): return 1', 'def f(x):\n if x: return 1\n return 2', {'changed': 1}),
            ('duplicate-declarations', 'def f(): pass', 'def f(): pass\ndef f(): pass', {'after_only': 1}),
            ('literal-mutable-defaults', 'def f(x=None): pass', 'def f(x=[]): pass', {'after_only': 1}),
            ('broad-exception-handlers', 'def f():\n try: pass\n except ValueError: pass', 'def f():\n try: pass\n except Exception: pass', {'after_only': 1}),
            ('empty-exception-handlers', 'def f():\n try: pass\n except ValueError: raise', 'def f():\n try: pass\n except ValueError: pass', {'after_only': 1}),
            ('finally-control-exits', 'def f():\n try: return 1\n finally: pass', 'def f():\n try: return 1\n finally: return 2', {'after_only': 1}),
            ('duplicate-literal-keys', 'def f(): return {1:2,2:3}', 'def f(): return {1:2,True:3}', {'after_only': 1}),
            ('async-blocking-markers', 'import time\nasync def f(): pass', 'import time\nasync def f(): time.sleep(1)', {'after_only': 1}),
            ('module-executable-calls', 'x=1', 'x=private_marker()', {'after_only': 1}),
            ('after-terminal-statements', 'def f(): return 1', 'def f():\n return 1\n x=1', {'after_only': 1}),
        )
        for workflow, before, after, expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        result=json.loads(self.invoke('async-blocking-markers','import time\nasync def f(): pass','import time\nasync def f(time): time.sleep(1)').stdout)
        self.assertEqual(result['status'],'limited_evidence')
        self.assertEqual(result['counts']['after_only'],0)
        self.positive('after-terminal-statements','def f(): pass','def f():\n if x: return 1\n x=2',{'after_only':0,'changed':0})
        self.positive('duplicate-literal-keys','def f(): pass','def f(): return {1:2,2:3}',{'after_only':0})

    def test_refactoring_workflows(self):
        cases = (
            ('exact-body-relocation', 'def old():\n x=1\n y=x+2\n return y', 'def new():\n x=1\n y=x+2\n return y', {'changed': 1}),
            ('literal-mutable-class-state', 'class One:\n shared = ()', 'class One:\n shared = ["PRIVATE_SOURCE_CANARY"]', {'after_only': 1}),
            ('raise-target-drift', "def f(): raise ValueError('x')", "def f(): raise TypeError('y')", {'before_only': 1, 'after_only': 1}),
            ('open-context-markers', "def f(): return open('x')", "def f():\n with open('x') as fd: return fd.read()", {'changed': 1}),
            ('instance-write-sites', 'class C:\n def __init__(self): self.x=1', 'class C:\n def __init__(self): self.x=1; self.y=2', {'after_only': 1}),
            ('scope-declaration-drift', 'def f(): pass', 'def f():\n global x\n x=1', {'after_only': 1}),
            ('source-docstrings', 'def f():\n "old"\n pass', 'def f():\n "new"\n pass', {'changed': 1}),
            ('comment-debt-markers', '# TODO do this\npass', '# FIXME new thing\npass', {'before_only': 1, 'after_only': 1}),
            ('import-binding-collisions', 'import a as x', 'import a as x\nimport b as x', {'after_only': 1}),
            ('local-call-shapes', 'def f(x): pass\ndef g(): f(1)', 'def f(x): pass\ndef g(): f(x=1)', {'before_only': 1, 'after_only': 1}),
        )
        for workflow, before, after, expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        self.positive('comment-debt-markers','x="TODO"','x="FIXME"',{'changed':0,'after_only':0})
        self.positive('import-binding-collisions','import a.b','import a.b\nimport a.c',{'changed':0,'after_only':0})

    def test_saved_git_metadata_workflows(self):
        oid="a"*40
        common=("# branch.oid "+oid+"\0# branch.head main\0")
        prefix=common+"# branch.upstream origin/main\0# branch.ab +0 -0\0"
        tr=lambda xy,sub,path:f"1 {xy} {sub} 100644 100644 100644 {oid} {oid} {path}\0"
        rn=f"2 R. N... 100644 100644 100644 {oid} {oid} R87 new\0old\0"
        un=f"u UU N... 100644 100644 100644 100644 {oid} {oid} {oid} conflicted\0"
        wt=lambda branch,tail="":f"worktree /private/PRIVATE_SOURCE_CANARY\0HEAD {oid}\0branch refs/heads/{branch}\0{tail}\0"
        cases=(
            ("staging-divergence",prefix+tr("M.","N...","a"),prefix+tr("MM","N...","a"),{"after_only":1}),
            ("untracked-work",prefix,prefix+"? PRIVATE_SOURCE_CANARY\0",{"after_only":1}),
            ("unmerged-worktree",prefix,prefix+un,{"after_only":1}),
            ("pending-renames",prefix,prefix+rn,{"after_only":1}),
            ("branch-tracking",prefix,prefix.replace("+0 -0","+3 -2"),{"changed":1}),
            ("submodule-worktree",prefix+tr(".M","SC..","sub"),prefix+tr(".M","S.MU","sub"),{"changed":1}),
            ("worktree-availability",wt("main"),wt("main","locked private reason\0"),{"after_only":1}),
            ("branch-occupancy",wt("main"),wt("new"),{"before_only":1,"after_only":1}),
            ("hidden-index-flags","H a\0","s a\0",{"after_only":1}),
            ("tracked-ignored-files","a\0","a\0b\0",{"after_only":1,"same":1}),
        )
        for workflow,before,after,expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        for workflow,data in (("staging-divergence",prefix+"1 invalid"),("pending-renames",prefix+rn[:-4]),("branch-occupancy",wt("main")[:-1]),("hidden-index-flags","X a\0"),("tracked-ignored-files","a\0a\0")):
            self.assertEqual(self.invoke(workflow,data,data).returncode,2,workflow)

    def test_actual_native_git_metadata_control(self):
        import shutil
        executable=shutil.which("git")
        if not executable:
            self.skipTest("native Git unavailable for controlled fixture")
        repo=self.root/"controlled"
        repo.mkdir()
        env={**os.environ,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull}
        def git(*args):
            return subprocess.run([executable,"-c","core.hooksPath="+os.devnull,*args],cwd=repo,env=env,capture_output=True,check=True).stdout
        git("init","-q")
        git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","-c","commit.gpgsign=false","commit","-q","--allow-empty","-m","initial")
        before=git("status","--porcelain=v2","-z","--branch","--untracked-files=all")
        (repo/"a").write_text("x")
        git("add","a")
        (repo/"a").write_text("y")
        (repo/"b").write_text("z")
        after=git("status","--porcelain=v2","-z","--branch","--untracked-files=all")
        self.positive("staging-divergence",before,after,{"after_only":1})
        self.positive("untracked-work",before,after,{"after_only":1})
        actual=git("worktree","list","--porcelain","-z")
        self.positive("branch-occupancy",actual,actual,{"same":1})
        index=git("ls-files","-v","-z")
        git("update-index","--assume-unchanged","a")
        self.positive("hidden-index-flags",index,git("ls-files","-v","-z"),{"after_only":1})
        old_stage=git("ls-files","--stage","-z")
        old_eol=git("ls-files","--eol","-z")
        git("update-index","--no-assume-unchanged","a")
        (repo/"a").write_bytes(b"changed\r\n")
        git("add","a")
        self.positive("index-object-records",old_stage,git("ls-files","--stage","-z"),{"changed":1})
        self.positive("index-worktree-eol",old_eol,git("ls-files","--eol","-z"),{"changed":1})
        git("config","--local","core.autocrlf","false")
        export=lambda:git("config","--local","--null","--get-regexp",r"^core\.autocrlf$")
        old_config=export()
        git("config","--local","core.autocrlf","input")
        self.positive("git-local-settings",old_config,export(),{"changed":1})
        def log():
            return git("log","-z","--format=%H%x00%T%x00%P%x00%ct%x00%at%x00%s")
        initial=log()
        base=git("rev-parse","HEAD").decode().strip()
        before_cherry=git("cherry",base,"HEAD")
        git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","-c","commit.gpgsign=false","commit","-q","--allow-empty","-m","stage files")
        after_cherry=git("cherry",base,"HEAD")
        self.positive("cherry-patch-equivalence",before_cherry,after_cherry,{"after_only":1})
        before_fixup=log()
        git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","-c","commit.gpgsign=false","commit","-q","--allow-empty","-m","fixup! stage files")
        after_fixup=log()
        self.positive("autosquash-markers",before_fixup,after_fixup,{"after_only":1})
        self.positive("same-tree-first-parent",before_fixup,after_fixup,{"after_only":1})
        actual=json.loads(self.invoke("commit-metadata-disagreement",initial,after_fixup).stdout)
        self.assertEqual(actual["counts"]["same_id_metadata_disagreements"],0)


    def test_source_level_test_intent(self):
        cases = (
            ('local-fixture-dependency-cycles', '@pytest.fixture\ndef a(b): pass\n@pytest.fixture\ndef b(): pass', '@pytest.fixture\ndef a(b): pass\n@pytest.fixture\ndef b(a): pass', {'after_only': 1}),
            ('test-selection-markers', 'def test_a(): pass', '@pytest.mark.xfail\ndef test_a(): pass', {'after_only': 1}),
            ('test-parametrized-inputs', "@pytest.mark.parametrize('x',[1,2])\ndef test_a(x): pass", "@pytest.mark.parametrize('x',[1,3])\ndef test_a(x): pass", {'changed': 1}),
            ('fixture-lifetime-markers', "@pytest.fixture(scope='function')\ndef thing(): pass", "@pytest.fixture(scope='session')\ndef thing(): pass", {'changed': 1}),
            ('test-fixture-markers', "@pytest.mark.usefixtures('one')\ndef test_a(): pass", "@pytest.mark.usefixtures('two')\ndef test_a(): pass", {'before_only': 1, 'after_only': 1}),
            ('test-assertion-sites', 'def test_a(): assert True', 'def test_a(): pass', {'before_only': 1}),
            ('test-exception-expectations', 'def test_a():\n with pytest.raises(ValueError): pass', 'def test_a():\n with pytest.raises(TypeError): pass', {'before_only': 1, 'after_only': 1}),
            ('test-warning-expectations', 'def test_a():\n with pytest.warns(UserWarning): pass', 'def test_a():\n with pytest.warns(DeprecationWarning): pass', {'before_only': 1, 'after_only': 1}),
            ('test-mock-targets', "@mock.patch('p.one')\ndef test_a(m): pass", "@mock.patch('p.two')\ndef test_a(m): pass", {'before_only': 1, 'after_only': 1}),
            ('test-warning-filters', "@pytest.mark.filterwarnings('ignore:old')\ndef test_a(): pass", "@pytest.mark.filterwarnings('error:new')\ndef test_a(): pass", {'before_only': 1, 'after_only': 1}),
        )
        for workflow, before, after, expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        result=json.loads(self.invoke('test-parametrized-inputs',"@pytest.mark.parametrize('x',[1])\ndef test_a(x): pass","@pytest.mark.parametrize('x',make_cases())\ndef test_a(x): pass").stdout)
        self.assertEqual(result['status'],'limited_evidence')
        self.positive('test-assertion-sites','def helper(): assert True','def helper(): pass',{'before_only':0,'changed':0})

    def test_runtime_boundary_markers(self):
        cases = (
            ('logging-level-sites', "def f(): logger.info('a')", "def f(): logger.error('a')", {'before_only': 1, 'after_only': 1}),
            ('exception-cause-syntax', 'def f(): raise ValueError()', 'def f(): raise ValueError() from None', {'before_only': 1, 'after_only': 1}),
            ('deprecation-warning-sites', 'def f(): pass', "def f(): warnings.warn('x',DeprecationWarning,stacklevel=2)", {'after_only': 1}),
            ('timeout-arguments', "def f(): requests.get('x')", "def f(): requests.get('x',timeout=4)", {'before_only': 1, 'after_only': 1}),
            ('subprocess-shell-keyword', "def f(): subprocess.run('x',shell=False)", "def f(): subprocess.run('x',shell=True)", {'before_only': 1, 'after_only': 1}),
            ('temporary-cleanup-markers', 'def f(): tempfile.NamedTemporaryFile(delete=True)', 'def f(): tempfile.NamedTemporaryFile(delete=False)', {'before_only': 1, 'after_only': 1}),
            ('text-file-encoding', "def f(): open('x','r')", "def f(): open('x','r',encoding='utf-8')", {'before_only': 1, 'after_only': 1}),
            ('file-access-mode', "def f(): open('x','a')", "def f(): open('x','w')", {'before_only': 1, 'after_only': 1}),
            ('json-emitter-options', 'def f(): json.dumps(x,sort_keys=False)', 'def f(): json.dumps(x,sort_keys=True)', {'before_only': 1, 'after_only': 1}),
            ('datetime-timezone-markers', 'def f(): datetime.now()', 'def f(): datetime.now(tz=timezone.utc)', {'before_only': 1, 'after_only': 1}),
        )
        for workflow, before, after, expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        self.positive('text-file-encoding',"def f(): open('x','rb')","def f(): open('x','wb')",{'changed':0,'after_only':0,'before_only':0})
        result=json.loads(self.invoke('timeout-arguments',"def f(): requests.get('x')","def f(): requests.get('x',**opts)").stdout)
        self.assertEqual(result['status'],'limited_evidence')

    def test_class_model_contracts(self):
        cases = (
            ('enum-member-declarations', 'class C(Enum):\n x=1', 'class C(Enum):\n x=2', {'changed': 1}),
            ('typed-dictionary-contract', 'class C(TypedDict):\n x:int', 'class C(TypedDict,total=False):\n x:int', {'changed': 1}),
            ('namedtuple-layout', 'class C(NamedTuple):\n x:int\n y:str', 'class C(NamedTuple):\n y:str\n x:int', {'changed': 1}),
            ('slot-declarations', "class C:\n __slots__=('x','y')", "class C:\n __slots__=('x','z')", {'changed': 1}),
            ('pattern-match-layout', "class C:\n __match_args__=('x','y')", "class C:\n __match_args__=('y','x')", {'changed': 1}),
            ('abstract-method-markers', 'class C:\n def f(self): pass', 'class C:\n @abstractmethod\n def f(self): pass', {'after_only': 1}),
            ('property-accessors', 'class C:\n @property\n def f(self): pass', 'class C:\n @property\n def f(self): pass\n @f.setter\n def f(self,val): pass', {'changed': 1}),
            ('overload-sets', '@overload\ndef f(x:int): ...\ndef f(x): pass', '@overload\ndef f(x:str): ...\ndef f(x): pass', {'changed': 1}),
            ('equality-hash-contract', 'class C:\n def __eq__(self,o): pass', 'class C:\n def __eq__(self,o): pass\n __hash__=None', {'changed': 1}),
            ('context-protocol-pairs', 'class C:\n def __enter__(self): pass', 'class C:\n def __enter__(self): pass\n def __exit__(self,*args): pass', {'changed': 1}),
        )
        for workflow, before, after, expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        self.positive('slot-declarations',"class C:\n __slots__=('x','y')","class C:\n __slots__=('y','x')",{'same':1,'changed':0})
        result=json.loads(self.invoke('typed-dictionary-contract','class C(TypedDict):\n x:int','class C(TypedDict,total=unknown):\n x:int').stdout)
        self.assertEqual(result['status'],'limited_evidence')

    def test_saved_git_details(self):
        a="a"*40
        b="b"*40
        stage=lambda oid,n:f"100644 {oid} {n}\tpath\0"
        cases=(
            ("index-object-records",stage(a,0),stage(b,0),{"changed":1}),
            ("cherry-patch-equivalence",f"+ {a}\n",f"- {a}\n+ {b}\n",{"changed":1,"after_only":1}),
            ("resolve-undo-records","",stage(a,1)+stage(b,2),{"after_only":1}),
            ("index-worktree-eol","i/lf    w/lf    attr/text\tp\0","i/lf    w/crlf    attr/text\tp\0",{"changed":1}),
            ("git-attribute-drivers","p\0filter\0old\0","p\0filter\0new\0",{"changed":1}),
            ("ignore-rule-provenance","\0".join((".gitignore","1","old","p","")),"\0".join((".gitignore","2","new","p","")),{"changed":1}),
            ("sparse-selection-records","a\nb\n","a\nc\n",{"before_only":1,"after_only":1}),
            ("tag-reference-targets",f"{a} refs/tags/v1\n",f"{b} refs/tags/v1\n",{"changed":1}),
            ("reflog-recorded-sequence",f"{a}\n{b}\n",f"{b}\n{a}\n",{"changed":1}),
            ("git-local-settings","core.autocrlf\nfalse\0","core.autocrlf\ninput\0",{"changed":1}),
        )
        for workflow,before,after,expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        bad=stage(a,0)+stage(b,2)
        self.assertEqual(self.invoke("index-object-records",bad,bad).returncode,2)
        self.assertEqual(self.invoke("git-attribute-drivers","p\0filter\0","p\0filter\0").returncode,2)
        self.assertEqual(self.invoke("git-local-settings","credential.helper\nPRIVATE_SOURCE_CANARY\0","").returncode,2)

    def test_saved_patch_content_and_parallel_review(self):
        def patch(old,new,*,path="a.py",start=1):
            o=old.splitlines()
            n=new.splitlines()
            header=f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n--- a/{path}\n+++ b/{path}\n@@ -{start},{len(o)} +{start},{len(n)} @@\n"
            return header+"".join("-"+x+"\n" for x in o)+"".join("+"+x+"\n" for x in n)
        clean=patch("x=1","x=2")
        variants=(
            ("patch-conflict-markers",patch("x=1","<<<<<<< HEAD")),
            ("patch-trailing-whitespace",patch("x=1","x=2 ")),
            ("patch-eof-markers",clean+"\\ No newline at end of file\n"),
            ("patch-exact-readded-lines",patch("substantial_line()\nother","other\nsubstantial_line()")),
            ("patch-indentation-edits",patch("    substantial_line()","  substantial_line()")),
            ("patch-shebang-edits",patch("#!/bin/sh","#!/bin/bash")),
            ("patch-python-encoding-cookie",patch("# coding: latin1","# coding: utf-8")),
            ("patch-spdx-notice-edits",patch("# SPDX-License-Identifier: A","# SPDX-License-Identifier: B")),
        )
        for workflow,other in variants:
            with self.subTest(workflow=workflow):
                self.positive(workflow,clean,other,{"after_only":1})
        for workflow,a,b,key,expected in (
            ("patch-parallel-edit-overlap",clean,patch("x=1","x=3"),"shared_removed_coordinates",1),
            ("patch-parallel-edit-overlap",clean,patch("y=1","y=3",start=3),"shared_removed_coordinates",0),
            ("patch-base-context-disagreement",clean,patch("x=9","x=3"),"different_recorded_old_text",1),
            ("patch-base-context-disagreement",clean,patch("x=1","x=3"),"different_recorded_old_text",0),
        ):
            result=json.loads(self.invoke(workflow,a,b).stdout)
            self.assertEqual(result["counts"][key],expected)
        limited=json.loads(self.invoke("patch-parallel-edit-overlap",clean,clean,scope=False).stdout)
        self.assertEqual(limited["status"],"limited_evidence")
        self.assertEqual(limited["rows"],[])
        self.assertEqual(self.invoke("patch-conflict-markers",clean[:-2],clean).returncode,2)

    def test_saved_commit_history(self):
        a,b,c,d,t,u=[x*40 for x in "abcdef"]
        def rec(oid,tree,parents="",ct=100,at=100,subject="PRIVATE_SOURCE_CANARY"):
            return "\0".join((oid,tree,parents,str(ct),str(at),subject,""))
        root=rec(a,t)
        chain=root+rec(b,u,a,101,101)
        cases=(
            ("merge-parent-records",chain,chain+rec(c,u,a+" "+b),{"after_only":1}),
            ("selected-parent-gaps",root,rec(b,t,a),{"after_only":1}),
            ("same-tree-first-parent",root,root+rec(b,t,a),{"after_only":1}),
            ("separate-tree-observations",chain,chain+rec(c,t,b,102,102),{"after_only":1}),
            ("parent-timestamp-anomalies",root,root+rec(b,u,a,90,90),{"after_only":1}),
            ("authored-committed-gap",root,root+rec(b,u,a,108,100),{"after_only":1}),
            ("autosquash-markers",root,root+rec(b,u,a,101,101,"fixup! PRIVATE_SOURCE_CANARY"),{"after_only":1}),
            ("selected-history-tips",root,chain,{"before_only":1,"after_only":1}),
            ("selected-history-components",root,root+rec(b,u),{"after_only":1,"same":1}),
        )
        for workflow,before,after,expected in cases:
            with self.subTest(workflow=workflow):
                self.positive(workflow,before,after,expected)
        good=json.loads(self.invoke("commit-metadata-disagreement",root,root).stdout)
        self.assertEqual(good["counts"]["same_id_metadata_disagreements"],0)
        inconsistent=json.loads(self.invoke("commit-metadata-disagreement",root,rec(a,u)).stdout)
        self.assertEqual(inconsistent["status"],"limited_evidence")
        self.assertEqual(inconsistent["counts"]["same_id_metadata_disagreements"],1)
        self.assertEqual(inconsistent["rows"][0]["different_recorded_metadata_fields"],["tree"])
        self.assertEqual(self.invoke("merge-parent-records",rec(a,t,b)+rec(b,u,a),root).returncode,2)
        self.assertEqual(self.invoke("merge-parent-records",root+root,root).returncode,2)

    def test_deduplicated_source_review_tasks(self):
        result=json.loads(self.invoke("local-fixture-dependency-cycles","@pytest.fixture\ndef a(): pass",
            "@pytest.fixture\ndef a(a): pass\n@pytest.fixture\ndef b(a): pass").stdout)
        self.assertEqual(result["status"],"limited_evidence")
        self.assertEqual(result["counts"]["after_only"],0)
        self.positive("local-fixture-dependency-cycles", "@pytest.fixture\ndef a(b=0): pass\n@pytest.fixture\ndef b(): pass",
            "@pytest.fixture\ndef a(b=0): pass\n@pytest.fixture\ndef b(a): pass", {"after_only":0})
        result=self.positive("local-fixture-dependency-cycles", "@pytest.fixture\ndef a(b): pass\n@pytest.fixture\ndef b(): pass",
            "@pytest.fixture\ndef a(b): pass\n@pytest.fixture\ndef b(a): pass\n@pytest.fixture\ndef c(b): pass", {"after_only":1})
        self.assertEqual(result["rows"][0]["after"]["written_cycle_members"],2)
        self.assertEqual(result["rows"][0]["after"]["within_cycle_dependency_edges"],2)
        uncertain=json.loads(self.invoke("local-fixture-dependency-cycles","pass",
            "@pytest.fixture(name='different')\ndef a(a): pass").stdout)
        self.assertEqual(uncertain["status"],"limited_evidence")
        self.assertEqual(uncertain["counts"]["after_only"],0)
        self.positive("literal-mutable-class-state","class C:\n value = {}","class C:\n value = {'a': 1}",{"changed":1})
        self.positive("literal-mutable-class-state","class C:\n def f(self): self.x=[]",
            "class C:\n def f(self): self.x=[1]",{"changed":0,"after_only":0})
        a="a"*40
        result=self.positive("cherry-patch-equivalence",f"+ {a}\n",f"- {a}\n",{"changed":1})
        self.assertEqual(result["rows"][0]["after"]["recorded_patch_equivalence"],"equivalent_patch_recorded")
        for invalid in (f"+ {a} PRIVATE_SOURCE_CANARY\n",f"+ {a}\n- {a}\n",f"+ {a}\n+ {'b'*64}\n"):
            self.assertEqual(self.invoke("cherry-patch-equivalence","",invalid).returncode,2)

    def test_catalog_bounds_and_strict_metadata(self):
        from coverwhy_source_review.__main__ import WORKFLOWS
        from coverwhy_source_review import history, patch_review
        from collections import Counter
        catalog=json.loads((ROOT/"docs/source-review-workflows.json").read_text())["workflows"]
        self.assertEqual(len(catalog),100)
        self.assertEqual(Counter(row["batch"] for row in catalog),Counter({i:10 for i in range(1,11)}))
        self.assertEqual({row["workflow"] for row in catalog},set(WORKFLOWS)|set(history.PAIR_WORKFLOWS)|set(patch_review.PAIR_WORKFLOWS))
        for row in catalog:
            name=row["workflow"]
            if name in WORKFLOWS:
                self.assertEqual((row["question"],row["limits"]),(WORKFLOWS[name][0],WORKFLOWS[name][2]))
        source="\n".join(f"def PRIVATE_SOURCE_CANARY_{i}(): pass" for i in range(220))
        result=json.loads(self.invoke("callable-inventory",source,"pass").stdout)
        self.assertEqual((result["counts"]["before_only"],len(result["rows"]),result["omitted_changed_rows"]),(220,150,70))
        oid="a"*40
        header=f"# branch.oid {oid}\0# branch.head main\0"
        malformed=(
            f"u MM N... 100644 100644 100644 100644 {oid} {oid} {oid} p\0",
            f"1 R. N... 100644 100644 100644 {oid} {oid} p\0",
            f"2 M. N... 100644 100644 100644 {oid} {oid} R100 p\0q\0",
            f"1 MM N... 100644 100644 100644 {oid} {'b'*64} p\0",
        )
        for record in malformed:
            self.assertEqual(self.invoke("unmerged-worktree",header+record,header).returncode,2)
        rec=lambda h:"\0".join((h,"e"*40,"","10","10","subject",""))
        result=json.loads(self.invoke("commit-metadata-disagreement",rec("a"*40),rec("b"*40)).stdout)
        self.assertEqual(result["status"],"limited_evidence")

    def test_malformed_and_ambiguous(self):
        bad = self.invoke("parameter-contract", "def f(:", "pass")
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, "")
        self.assertEqual(self.invoke("parameter-contract", b"\xff", "pass").returncode, 2)
        self.assertEqual(self.invoke("parameter-contract", b"x"*525_000, "pass").returncode, 2)
        result = json.loads(self.invoke("callable-inventory", "def f(): pass\ndef f(): pass", "def f(): pass").stdout)
        self.assertEqual(result["ambiguous_identities"], 1)
        self.assertEqual(result["status"], "limited_evidence")
        self.assertEqual(result["counts"]["changed"], 0)
        result = json.loads(self.invoke("parameter-contract", "def f(): pass", "def f(x): pass", scope=False).stdout)
        self.assertFalse(result["scope_asserted_by_user"])
        self.assertEqual(result["status"], "limited_evidence")

    def test_no_execution_and_path_privacy(self):
        marker = self.root / "should-not-exist"
        example = "from pathlib import Path\nPath(" + repr(str(marker)) + ").write_text('x')\ndef f(): pass"
        self.assertEqual(self.invoke("callable-inventory", example, example).returncode, 0)
        self.assertFalse(marker.exists())
        try:
            os.link(self.before, self.root / "hard.py")
        except OSError:
            return  # environment may not support creating hardlinks
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_source_review", "callable-inventory", str(self.before), str(self.after)], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(CANARY, result.stderr + result.stdout)

if __name__ == "__main__":
    unittest.main()
