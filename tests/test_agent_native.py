import unittest,tempfile,sys
from pathlib import Path
import agent_project as project
import agent_native as runner

class Native(unittest.TestCase):
    def test_no_implicit_nuget_download(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp, patch('requests.get') as get:
            for invalid in ('', 'Library==1.2.3', '../pkg==1.2.3 --hash=sha256:'+'1'*64):
                with self.assertRaises(ValueError):
                    runner.nuget_refs(Path(tmp),invalid,'net10.0',lambda:None)
            get.assert_not_called()

    def test_icon_review_and_bounds(self):
        from unittest.mock import patch
        from agent_grounding import icon_target
        from PIL import Image
        frame=Image.new('RGB',(801,601))
        point=dict(kind='menu',x=250,y=500)
        for proposal,review,expected in [(point,'menu',('menu',(188,288,24,24))),
                (point,'back',None),(dict(point,y=12),'menu',None),(dict(point,x=1200),'menu',None)]:
            with patch('agent_desktop_workflow.vision',side_effect=[proposal,dict(kind=review)]):
                self.assertEqual(icon_target(None,{},frame,'find tools',[]),expected)
    def test_rank_called_class_over_constants(self):
        files={'Program.cs':'Handler.Process(Input.Value);','Handler.cs':'class Handler { void Process(){} }'}
        files.update({f'Data{i}.cs':f'class Data{i} {{ const int Value={i}; }}' for i in range(100)})
        self.assertEqual(set(project.relevant(files,'Program.cs','debug',[],[])),{'Program.cs','Handler.cs'})
    def test_only_explicit_install(self):
        import agent_goal
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'Sample'
            p.mkdir()
            (p/'main.py').write_text('print(1)')
            (p/'tests.json').write_text('[]')
            self.assertTrue(agent_goal.plan('Install locked dependencies and test project Sample',tmp)['install'])
            self.assertNotIn('install',agent_goal.plan('Test project Sample',tmp))
    def test_imported_calls(self):
        import ast
        old=ast.parse('from module import calc as f\nprint(f(1))')
        project.preserve_calls(old,ast.parse('from module import calc as f\nprint(f(2))'))
        with self.assertRaises(ValueError):project.preserve_calls(old,ast.parse('print(2)'))
    def test_many_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp).resolve()
            (p/'main.py').write_text('from billing import quote')
            (p/'tests.json').write_text('[]')
            for i in range(100):(p/f'other{i}.py').write_text('x=1')
            (p/'billing.py').write_text('def quote():return 0')
            files=runner.snapshot(p)
            self.assertEqual(103,len(files))
            context=project.relevant(files,'main.py','debug',[],[])
            self.assertIn('billing.py',context)
            self.assertLessEqual(len(context),10)
    def test_lock_rejects_options_and_unpinned_packages(self):
        for spec in ('--extra-index-url https://example.org','example==1','-e .','name @ file:///x',''):
            with self.assertRaises(ValueError):runner.install_locked(None,spec,lambda:None)
    def test_console_cases(self):
        self.assertEqual(project.suite('[{"stdin":"a","stdout":"b"}]')[0]['stdout'],'b')
        with self.assertRaises(ValueError):project.suite('[{"stdin":1,"stdout":2}]')
    def test_source_changes_invalidate_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            p=root/'Demo'
            p.mkdir()
            for name in ('main.cpp','module.hpp','module.cpp','tests.json'):(p/name).write_text('test')
            before=project.snapshot(root,'Demo')
            self.assertEqual(len(before),4)
            (p/'module.hpp').write_text('changed')
            self.assertNotEqual(project.digest(before),project.digest(project.snapshot(root,'Demo')))
            (p/'main.py').write_text('test')
            with self.assertRaises(ValueError):project.snapshot(root,'Demo')
    @unittest.skipUnless(sys.platform=='win32' and Path(sys.executable).with_name('python312.zip').exists(),'Packaged Windows runtime')
    def test_offline_only(self):
        with self.assertRaisesRegex(ValueError,'exact installed'):
            runner.test({'main.py':'pass','requirements.txt':'-r other.txt'},'main.py',[dict(stdin='',stdout='')])
