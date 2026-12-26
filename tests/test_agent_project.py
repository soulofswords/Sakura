import unittest,tempfile,json
from pathlib import Path
import agent_project as project
import agent_pixels as pixels

class ProjectTests(unittest.TestCase):
    def test_reject_path(self):
        with self.assertRaises(ValueError):project.snapshot(Path.cwd(),'../outside')
    def test_invalid_tests(self):
        for raw in ['[]','[{}]','[{"args": [],"expected": NaN}]']:
            with self.assertRaises(ValueError):project.suite(raw)
    def test_changed_source(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d).resolve()/'Example'
            p.mkdir()
            (p/'tests.json').write_text('[{"args":[],"expected":3}]')
            plan=project.plan('Debug project Example',d)
            (p/'index.js').write_text('changed')
            with self.assertRaisesRegex(ValueError,'changed'):
                project.execute(plan,{'workspace':d},None,None,[])
    def test_unique_safe_labels(self):
        rows=[dict(text=t,box=[5,60,100,20]) for t in ['Browse','Browse','Orders','Delete','Pay now','Terminal','Install']]
        self.assertEqual(list(pixels.choices(rows)),['Orders'])
    def test_runtime_notes(self):
        self.assertEqual(len(project.js_notes(r"input.replace(/\W+/g,'').trim('x')")),2)
        self.assertEqual(project.js_notes("input.trim()"),[])
    def test_nested_graph(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d).resolve()
            p=base/'Sample'/'src'
            p.mkdir(parents=True)
            (p/'index.ts').write_text("import {foo} from './lib'; export default foo")
            (p/'lib.js').write_text("exports.foo=x=>x;")
            (p/'other.js').write_text("unrelated")
            self.assertEqual(set(project.snapshot(base,'Sample')),{'src/index.ts','src/lib.js','tests.json'})
            (p/'lib.js').write_text("require('../../different')")
            with self.assertRaises(ValueError):project.snapshot(base,'Sample')
