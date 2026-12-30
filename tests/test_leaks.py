"""vetolib/leaks.py, on real commits. The fake keys are put together while the test runs."""

import unittest

import helpers
from helpers import FAKE_KEY
from vetolib import leaks
from vetolib.repo import Attention

A = "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7" * 8  # random-looking filler


def join(*parts):
    return "".join(parts)


SECRETS = {
    "private key": [join("-----BEGIN ", kind, "PRIVATE KEY-----") for kind in ("", "RSA ", "OPENSSH ", "EC ",
                                                                             "ENCRYPTED ")]
    + [join("-----BEGIN PGP ", "PRIVATE KEY BLOCK-----")],
    "AWS key": [FAKE_KEY, join("ASIA", "ABCDEFGHIJKLMNOP"),
                join("aws_secret_access_key = ", A[:40]), join('AWS_SECRET_ACCESS_KEY="', A[:40], '"'),
                join("ABSK", A[:128])],
    "GitHub token": [join("ghp_", A[:36]), join("gho_", A[:36]), join("ghs_", A[:36]),
                     join("ghs_", "12345_", "eyJ", A[:30], ".", A[:30], ".", A[:30]),
                     join("github_pat_", A[:22], "_", A[:59])],
    "Google key": [join("AIza", A[:35]), join("AQ.", "Ab", A[:50]), join("GOCSPX-", A[:28]),
                   join("ya29.", A[:80])],
    "Slack token": [join("xoxb-", "1234567890-", "1234567890-", A[:24]), join("xoxp-", "12345-67890-", A[:30]),
                    join("xapp-", "1-A0123456789-", A[:40]), join("xoxe.", "xoxp-1-", A[:60]),
                    join("https://hooks.slack", ".com/services/", "T000/B000/", A[:24])],
    "OpenAI key": [join("sk-", A[:48]), join("sk-", A[:20], "T3Blbk", "FJ", A[:20]), join("sk-proj-", A[:80]),
                   join("sk-svcacct-", A[:80])],
    "Anthropic key": [join("sk-ant-", "api03-", A[:90]), join("sk-ant-", "oat01-", A[:90]),
                      join("sk-ant-", A[:60])],
    "OpenRouter key": [join("sk-or-v1-", A[:64])],
    "API key": [join("sk-", A[:32]), join("sk-", "a" * 32)],  # as DeepSeek, Zhipu, Moonshot and others give
    "password in a URL": [join("https://", "me:", A[:16], "@example.com/v1"),
                          join("url = 'http://", "me:", "p%40ss", "@db.example.com'")],
}
HARMLESS = ["AKIA is how they start", "-----BEGIN CERTIFICATE-----", "-----BEGIN PUBLIC KEY-----",
            "xoxb-your-token-here", "sk-proj-...", "task-proj-" + A[:40], "disk-" + A[:48],
            "aws_secret_access_key = os.environ['AWS_SECRET_ACCESS_KEY']", "ghp_xxx", A[:60],
            ".sk-circle-bounce-delay-animation {}", "https://me:$TOKEN@example.com/repo", "https://me:***@host",
            "https://me:<password>@host", "https://${USER}:${PASSWORD}@host", "https://example.com:8080/a@b",
            "git@example.com:owner/repo.git"]


class Leaks(helpers.TestCase):
    def setUp(self):
        super().setUp()
        # Without the door: leaks only reads commits, and the hook would run at each one (a second on Windows).
        self.project_ = self.project({"a.txt": "one\ntwo\n"}, door=False)
        self.old = self.project_.rev()

    def find(self, new="login", allowed=(), old=None):
        return leaks.find(self.project_.repo(), old or self.old, self.project_.rev(new), list(allowed))

    def found(self, **options):
        return sorted((leak.path, leak.line or 0, leak.kind) for leak in self.find(**options))

    def test_every_kind_and_never_the_secret_itself(self):
        lines = [(kind, secret) for kind, secrets in SECRETS.items() for secret in secrets]
        text = "".join("value: %s\n" % secret for _, secret in lines)
        commit = self.project_.work("login", {"settings.py": text})
        result = self.find()
        self.assertEqual(sorted((leak.line, leak.kind) for leak in result),
                         [(number, kind) for number, (kind, _) in enumerate(lines, 1)])
        self.assertEqual({(leak.commit, leak.path) for leak in result}, {(commit, "settings.py")})
        for _, secret in lines:
            self.assertNotIn(secret, repr(result))

    def test_harmless_lines(self):
        self.project_.work("login", {"notes.md": "\n".join(HARMLESS) + "\n"})
        self.assertEqual(self.find(), [])

    def test_committed_and_then_removed(self):
        first = self.project_.work("login", {"a.txt": "one\n%s\ntwo\n" % FAKE_KEY})
        self.project_.work("login", {"a.txt": "one\ntwo\n"})
        self.assertEqual(self.find(), [leaks.Leak(first, "a.txt", 2, "AWS key")])

    def test_file_names(self):
        bad = [".env", "web/.env.production", "certs/server.PEM", "a.p12", "b.pfx", "home/id_rsa", "id_ed25519"]
        fine = [".env.example", "web/.env.sample", ".env.template", "environment", "id_rsa.pub", "pem.txt"]
        self.project_.work("login", {name: "" for name in bad + fine})  # empty files have no lines at all
        self.assertEqual(sorted(leak.path for leak in self.find()), sorted(bad))
        self.assertEqual({leak.line for leak in self.find()}, {None})

    def test_an_example_file_is_still_read(self):
        self.project_.work("login", {".env.example": "KEY=%s\n" % FAKE_KEY})
        self.assertEqual(self.found(), [(".env.example", 1, "AWS key")])

    def test_removing_what_main_has_is_fine(self):
        old = self.project_.work("old", {".env": "KEY=%s\n" % FAKE_KEY})
        self.project_.work("old", {".env": None}, "clean up")
        self.assertEqual(self.find(new="old", old=old), [])

    def test_secrets_ok(self):
        self.project_.work("login", {"tests/fakes/key.pem": FAKE_KEY, "src/a.py": FAKE_KEY})
        self.assertEqual(self.found(allowed=["tests/fakes/**"]), [("src/a.py", 1, "AWS key")])

    def test_lines_that_look_like_headers(self):
        text = "++ %s\n-- b/x\ndiff --git a/.env b/.env\nnew file mode 100644\n@@ -0,0 +9 @@\n++ %s\n"
        self.project_.work("login", {"a.patch": text % (FAKE_KEY, FAKE_KEY)})
        self.assertEqual(self.found(), [("a.patch", 1, "AWS key"), ("a.patch", 6, "AWS key")])

    def tree(self, files):
        """The Git tree with {path: content}, made without files on disk: Windows and macOS take fewer names
        for those than Git does."""
        entries, below = [], {}
        for path, content in files.items():
            name, slash, rest = path.partition("/")
            if slash:
                below.setdefault(name, {})[rest] = content
            else:
                entries.append("100644 blob %s\t%s" % (self.project_.git("hash-object", "-w", "--stdin",
                                                                         input=content), name))
        entries += ["040000 tree %s\t%s" % (self.tree(inside), name) for name, inside in below.items()]
        return self.project_.git("mktree", "-z", input="".join(entry + "\0" for entry in entries))

    def test_unusual_file_names(self):
        names = ["a b/c d.txt", "价格 表.txt", 'say "x".txt', "tab\there.txt", "back\\slash.txt", "new\nline.txt",
                 b"caf\xe9.txt".decode("utf-8", "surrogateescape")]  # not UTF-8
        tree = self.tree({name: FAKE_KEY for name in names} | {"odd dir/ta\tb.pem": "", "a.txt": "one\ntwo\n"})
        self.project_.git("branch", "login", self.project_.git("commit-tree", tree, "-p", "main", "-m", "odd names"))
        self.assertEqual(sorted(leak.path for leak in self.find()), sorted(names + ["odd dir/ta\tb.pem"]))

    def test_a_key_in_a_file_name_is_blanked(self):
        self.project_.work("login", {FAKE_KEY + ".pem": ""})
        self.assertEqual([leak.path for leak in self.find()], ["***.pem"])

    def merged(self, resolution, both=None):
        """main and login each change something; login merges main and commits `resolution` with it."""
        self.project_.work("login", {"login.txt": "l\n"})
        self.project_.unguarded("commit", "--quiet", "--allow-empty", "-m", "outside")
        for path, content in (both or {}).items():
            self.project_.unguarded("add", "--", self.project_.write(path, content))
            self.project_.unguarded("commit", "--quiet", "-m", "on main")
        workspace = self.project_.worktree("login")
        self.project_.git("merge", "--quiet", "--no-ff", "--no-commit", "main", cwd=workspace)
        return self.project_.commit(resolution, "merge", cwd=workspace)

    def test_added_by_a_merge_commit(self):
        merge = self.merged({"a.txt": "one\n++ %s\ntwo\n" % FAKE_KEY, ".env": ""})
        self.assertEqual(sorted(self.find()), [leaks.Leak(merge, ".env", None, "environment file"),
                                               leaks.Leak(merge, "a.txt", 2, "AWS key")])

    def test_what_main_already_had_is_not_the_authors(self):
        # The merged file differs from both sides, so it is in the combined diff.
        self.merged({"a.txt": "zero\none\ntwo\n%s\n" % FAKE_KEY}, both={"a.txt": "one\ntwo\n%s\n" % FAKE_KEY})
        self.assertEqual(self.find(old=self.project_.rev()), [])

    def test_added_by_a_merge_commit_to_a_file_git_calls_binary(self):
        self.project_.work("login", {".gitattributes": "marked.txt binary\n", "marked.txt": "x\n",
                                     "zero.dat": "x\0\n"})
        merge = self.merged({"marked.txt": "x\n%s\n" % FAKE_KEY, "zero.dat": "x\0\n\0%s\n" % FAKE_KEY})
        self.assertEqual(sorted(self.find()), [leaks.Leak(merge, "marked.txt", 2, "AWS key"),
                                               leaks.Leak(merge, "zero.dat", 2, "AWS key")])

    def test_a_binary_line_main_already_had_is_not_the_authors(self):
        line = "\0%s\n" % FAKE_KEY
        self.project_.work("login", {"login.txt": "l\n"})
        self.project_.unguarded("add", "--", self.project_.write("z.dat", line))
        self.project_.unguarded("commit", "--quiet", "-m", "on main")
        workspace = self.project_.worktree("login")
        self.project_.git("merge", "--quiet", "--no-ff", "--no-commit", "main", cwd=workspace)
        self.project_.commit({"z.dat": line + "more\n"}, "merge", cwd=workspace)
        self.assertEqual(self.find(old=self.project_.rev()), [])

    def test_the_owners_settings_hide_nothing(self):
        for name, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("color.ui", "always"),
                            ("log.showSignature", "true"), ("log.showRoot", "false"),
                            ("diff.interHunkContext", "5"), ("diff.hide.textconv", "true")):
            self.project_.git("config", name, value)
        self.project_.work("login", {".gitattributes": "a.txt diff=hide\nbin.txt -diff\n",
                                     "a.txt": "%s\ntwo\n" % FAKE_KEY, "bin.txt": FAKE_KEY})
        # A branch with a root commit of its own.
        workspace = self.project_.worktree("login")
        self.project_.git("checkout", "--quiet", "--orphan", "alone", cwd=workspace)
        self.project_.git("rm", "-rfq", ".", cwd=workspace)
        self.project_.commit({"root.txt": FAKE_KEY}, "a root", cwd=workspace)
        self.project_.git("checkout", "--quiet", "login", cwd=workspace)
        self.project_.git("merge", "--quiet", "--allow-unrelated-histories", "-m", "join", "alone", cwd=workspace)
        self.assertEqual(self.found(), [("a.txt", 1, "AWS key"), ("bin.txt", 1, "AWS key"),
                                        ("root.txt", 1, "AWS key")])

    def test_a_replaced_commit_hides_nothing(self):
        commit = self.project_.work("login", {"a.txt": FAKE_KEY})
        self.project_.git("replace", commit, self.old)
        self.assertEqual(len(leaks.find(self.project_.repo(), self.old, commit, [])), 1)

    def test_git_failing_is_not_a_clean_result(self):
        with self.assertRaises(Attention):
            leaks.find(self.project_.repo(), self.old, "0" * 40, [])


if __name__ == "__main__":
    unittest.main()
