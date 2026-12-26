import unittest
import agent_editor as editor
import agent_goal as goal
from pathlib import Path
from tempfile import TemporaryDirectory

class EditorTests(unittest.TestCase):
    def test_filter_program(self):
        for src in ['print(sum(x**2 for x in [2,4] if x>2))','print(sum([x*x for x in [2,4] if x>2]))']:
            code=editor.compile_js(src)
            self.assertIn('.filter(',code)
            self.assertIn('.reduce(',code)
            self.assertIn('console.log(',code)

    def test_refuse_other_programs(self):
        for src in ['print(open(1))','import os','print("a")','print(2**80)','print([1]*200)','print(a.__class__)']:
            with self.assertRaises(ValueError):
                editor.compile_js(src)

    def test_visual_inputs(self):
        with TemporaryDirectory() as tmp:
            for name in ('A.txt','B.csv'):
                (Path(tmp)/name).write_text('Name,Amount\nSample,2')
            plan=goal.plan('Compare B.csv with A.txt',tmp)
            self.assertEqual([Path(d[0]).name for d in plan['documents']],['B.csv','A.txt'])
            self.assertIsNone(goal.plan('Compare B.csv and upload',tmp))

    def test_window_binding(self):
        import agent_computer_use as ui
        from unittest.mock import patch
        with patch.object(ui,'windows',return_value=[dict(title='Viewer',handle=1),dict(title='Viewer',handle=2)]):
            self.assertEqual(ui._named_window('Viewer',2)['handle'],2)
            with self.assertRaises(ValueError):ui._named_window('Viewer')
            with self.assertRaises(ValueError):ui._named_window('Viewer',3)

    def test_plain_request(self):
        import agent_desktop_workflow as d
        from unittest.mock import patch
        with TemporaryDirectory() as root,patch.object(d.ui,'windows',return_value=[]),patch.object(d.ui,'displays',return_value=[]):
            task=d.prepare(dict(goal='Use desktop: I need a tool to draw circles.',workspace=root))
            self.assertEqual(task['goal_task']['operation'],'visual')
            with self.assertRaises(ValueError):
                d.prepare(dict(goal='Use desktop: delete the folder',workspace=root))
