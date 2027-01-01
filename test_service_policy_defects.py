import json
import os

import test_service_policy_redteam as base


class DemonstratedDefects(base.Workspace):
    def sources(self):
        files = {"api/a.js": dict(base.FULL), "api/b.js": {1: 0, 2: 0, 3: 0, 4: 0}}
        for path in files:
            self.write(path, base.SOURCE)
        self.lcov("unit.info", files)

    def test_d1_vanished_source_not_recorded_by_the_diff(self):
        self.sources()
        config = dict(base.LCOV, project={"min": "60", "max_drop_pp": "0"})
        snapshot = self.snapshot(dict(base.LCOV))
        os.remove(str(self.root / "api/b.js"))
        self.lcov("unit.info", {"api/a.js": base.FULL})
        self.policy(config, "--baseline", snapshot, "--diff", self.write("c.patch", ""), code=1)
        good = self.write("c.patch", base.deleted("api/b.js", base.SOURCE))
        self.policy(config, "--baseline", snapshot, "--diff", good, code=0)

    def test_d2_copied_source_is_new_code(self):
        self.write("a.js", base.SOURCE)
        self.write("b.js", base.SOURCE)
        copy = "diff --git a/a.js b/b.js\nsimilarity index 100%\ncopy from a.js\ncopy to b.js\n"
        patch = self.write("c.patch", copy)
        config = dict(base.LCOV, patch={"min": "90"})
        for extra in ({}, {"b.js": {1: 0, 2: 0, 3: 0, 4: 0}}):
            self.lcov("unit.info", dict({"a.js": base.FULL}, **extra))
            self.policy(config, "--diff", patch, code=1)
        self.write("b.md", base.SOURCE)
        patch = self.write("c.patch", copy.replace("a.js", "a.md").replace("b.js", "b.md"))
        self.policy(config, "--diff", patch, code=0)

    def test_d3_diff_cut_after_the_file_headers(self):
        after = base.SOURCE + "e()\n"
        self.write("a.js", after)
        self.lcov("unit.info", {"a.js": {**base.FULL, 5: 0}})
        whole = base.modified("a.js", base.SOURCE, after)
        config = dict(base.LCOV, patch={"min": "90"})
        self.policy(config, "--diff", self.write("c.patch", whole[:whole.index("@@")]), code=2)
        self.policy(config, "--diff", self.write("c.patch", whole), code=1)
        mode = "diff --git a/a.js b/a.js\nold mode 100644\nnew mode 100755\n"
        self.policy(config, "--diff", self.write("c.patch", mode), code=0)

    def test_d4_go_blocks_missing_from_a_changed_file(self):
        after = base.GO_SOURCE + "\nfunc C(a int) int {\n\treturn a + 3\n}\n"
        self.write("go.mod", "module example.com/d\n")
        self.write("c/c.go", base.GO_SOURCE)
        first, second, third = (3, 19, 5, 1), (7, 19, 9, 1), (11, 19, 13, 1)
        self.write("unit.out", base.go_profile(first, second))
        snapshot = self.snapshot(base.GO)
        self.write("c/c.go", after)
        patch = self.write("c.patch", base.modified("c/c.go", base.GO_SOURCE, after))
        config = dict(base.GO, project={"min": "90"}, indirect={"max_lost_lines": 0})
        self.write("unit.out", base.go_profile(second, third))
        self.policy(config, "--baseline", snapshot, "--diff", patch, code=1)
        self.write("unit.out", base.go_profile(first, second, third))
        self.policy(config, "--baseline", snapshot, "--diff", patch, code=0)

    def test_d5_component_drop_across_a_recorded_rename(self):
        self.sources()
        snapshot = self.snapshot(base.LCOV)
        os.rename(str(self.root / "api"), str(self.root / "svc"))
        self.lcov("unit.info", {"svc/a.js": {1: 0, 2: 0, 3: 0, 4: 1}, "svc/b.js": {1: 0, 2: 0, 3: 0, 4: 0}})
        patch = self.write("c.patch", base.renamed("api/a.js", "svc/a.js") + base.renamed("api/b.js", "svc/b.js"))
        config = dict(base.LCOV, components={"svc": {"paths": ["svc/**"], "project": {"max_drop_pp": "0"}}})
        self.policy(config, "--baseline", snapshot, "--diff", patch, code=1)
        config["components"]["svc"]["paths"] = ["brand-new/**"]
        self.policy(config, "--baseline", snapshot, "--diff", patch, code=0)

    def test_d6_config_directory_with_glob_characters(self):
        self.write("api/a.js", base.SOURCE)
        self.write("app1/u-1.info", "SF:api/a.js\nDA:1,1\nend_of_record\n")
        own = self.write("app[1]/u-1.info", "SF:api/a.js\nDA:1,0\nend_of_record\n")
        config = {"schema_version": 1, "project": {"min": "80"}, "flags": {
            "unit": {"format": "lcov", "reports": ["u-*.info"], "expected_reports": 1}}}
        path = self.write("app[1]/coverwhy.json", json.dumps(config))
        command = ("-m", "coverwhy_policy", "--config", path, "--root", str(self.root))
        self.assertEqual(self.python(*command).returncode, 1)
        self.write("app[1]/" + os.path.basename(own), "SF:api/a.js\nDA:1,1\nDA:2,1\nend_of_record\n")
        os.remove(str(self.root / "app1/u-1.info"))
        self.assertEqual(self.python(*command).returncode, 0)

    def test_d8_blank_line_above_an_untouched_function(self):
        old = "int used(int a)\n{\n    return a;\n}\nint kept(int a)\n{\n    return a + 1;\n}\n"
        new = ("int used(int a)\n{\n    return a;\n}\nint fresh(int a)\n{\n    return a + 2;\n}\n\n"
               "int kept(int a)\n{\n    return a + 1;\n}\n")
        self.write("m.c", new)
        self.write("unit.info", "SF:m.c\nFN:1,used\nFN:5,fresh\nFN:10,kept\nFNDA:1,used\nFNDA:0,fresh\nFNDA:1,kept\n"
                                "FNF:3\nFNH:2\nDA:1,1\nDA:3,1\nDA:5,0\nDA:7,0\nDA:10,1\nDA:12,1\nend_of_record\n")
        patch = self.write("c.patch", base.modified("m.c", old, new))
        # Only fresh() changed and it never ran: 0 of 1, not 1 of 2.
        self.policy(dict(base.LCOV, functions={"patch": {"min": "50"}}), "--diff", patch, code=1)
        self.policy(dict(base.LCOV, functions={"patch": {"min": "0"}}), "--diff", patch, code=0)
