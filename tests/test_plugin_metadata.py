"""插件仓最小守卫测试（P1-5）：元数据、裸 except、TLS 校验与凭据形状。"""

import ast
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = ("wordlib", "marry", "jm_downloader", "video_parser", "haruka",
           "pseudo_persona", "music_parser")
VALID_MODES = {"napcat", "dual", "official"}


class PluginRepoGuardTest(unittest.TestCase):
    def test_metadata_and_version(self):
        for name in PLUGINS:
            p = os.path.join(ROOT, name + ".py")
            self.assertTrue(os.path.isfile(p), name)
            with open(p, encoding="utf-8") as f:
                src = f.read()
            tree = ast.parse(src)
            meta = {}
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name) and t.id.startswith("__") and t.id.endswith("__"):
                            try:
                                meta[t.id] = ast.literal_eval(node.value)
                            except Exception:
                                pass
            for key in ("__plugin_name_cn__", "__plugin_name_en__", "__plugin_version__",
                        "__plugin_desc__", "__supported_modes__", "__required_capabilities__"):
                self.assertIn(key, meta, f"{name} 缺少 {key}")
            self.assertTrue(set(meta["__supported_modes__"]) <= VALID_MODES, name)
            self.assertTrue(meta["__supported_modes__"], name)
            self.assertIsInstance(meta["__required_capabilities__"], list, name)
            self.assertRegex(str(meta["__plugin_version__"]), r"^\d+\.\d+\.\d+", name)

    def test_no_bare_except_or_tls_bypass_or_cookie_literals(self):
        for root, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "tests")]
            for f in files:
                if not f.endswith(".py"):
                    continue
                p = os.path.join(root, f)
                with open(p, encoding="utf-8") as f:
                    src = f.read()
                tree = ast.parse(src)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ExceptHandler):
                        self.assertIsNotNone(node.type, f"裸 except: {p}:{node.lineno}")
                self.assertNotIn("verify=False", src, p)
                self.assertNotRegex(src, r"(SESSDATA|bili_jct|sessionid)\s*=\s*['\"][A-Za-z0-9%]{16,}",
                                    f"疑似真实 Cookie 字面量: {p}")


if __name__ == "__main__":
    unittest.main()
