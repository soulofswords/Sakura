from unittest import TestCase
from unittest.mock import Mock, patch
import agent_desktop_workflow as desktop


class ActiveViewTests(TestCase):
    def read(self, replies):
        current = Mock(return_value={'title': 'Document'})
        with patch.object(desktop, 'observe', return_value=({'Layout':'selected'}, ['125%'])), \
             patch.object(desktop.ui, '_reviewed_frame', return_value=(object(),)), \
             patch('agent_pixels.inspect', return_value=[]), patch.object(desktop.time,'sleep'), \
             patch.object(desktop, 'vision', side_effect=replies):
            return desktop.read_visible(None, current(), 'read the zoom', [], current)

    def test_retries_partial_view(self):
        self.assertEqual(self.read([dict(answer='Loading',complete=False),
                                    dict(answer='125%',complete=True)]), '125%')

    def test_refuses_missing_evidence(self):
        with self.assertRaisesRegex(ValueError,'verify'):
            self.read([dict(answer='Zoom not available',complete=True)]*2)

    def check_evidence(self, answer, evidence):
        current = Mock(return_value={'title':'Viewer'})
        with patch.object(desktop, 'observe', return_value=({'Menu':''}, ['Scale 125%'])), \
             patch.object(desktop.ui, '_reviewed_frame', return_value=(object(),)), \
             patch('agent_pixels.inspect', return_value=[{'text':'No documents open'}]), \
             patch.object(desktop, 'vision', return_value=dict(answer=answer, evidence=evidence)):
            return desktop.visible_answer(None, current(), 'Find the view then read the scale', current)

    def test_read_before_navigation(self):
        self.assertIn('125%', self.check_evidence('Scale is 125%', ['125%']))
        self.assertIn('No documents', self.check_evidence('No documents', ['No documents open']))

    def test_reject_unsupported_answer(self):
        self.assertIsNone(self.check_evidence('Scale 250%', ['125%']))
        self.assertIsNone(self.check_evidence('Scale 250%', ['250%']))
        self.assertIsNone(self.check_evidence('Menu', ['Menu']))
        self.assertIsNone(self.check_evidence('Scale', []))

    def test_launch_survives_disappearing_startup_window(self):
        import os, psutil
        exe = psutil.Process().exe()
        job = dict(app='Test', exe=exe, file=None, modified=os.stat(exe).st_mtime_ns)
        splash = dict(handle=1, title='Starting', focused=True)
        main = dict(handle=2, title='Ready', focused=True)
        with patch.object(desktop, 'installed', return_value=exe), \
             patch('subprocess.Popen') as spawn, patch.object(desktop.time, 'sleep'), \
             patch.object(desktop.ui, 'windows', side_effect=[[],[splash],[main]]), \
             patch.object(desktop,'identity',side_effect=lambda r:[r['handle'],r['title'],os.getpid(),1]), \
             patch.object(desktop,'check_window',side_effect=[ValueError('gone'),main,main,main,main]):
            self.assertEqual(desktop.launch(job,'.',lambda:None)[0],2)
            spawn.assert_called_once()

    def test_native_menu_rejects_unlisted_path(self):
        api=Mock()
        api.GetMenu.return_value=1
        api.GetMenuItemCount.return_value=1
        api.GetSubMenu.return_value=2
        api.GetMenuState.return_value=0
        def label(handle,index,buf,*args):
            buf.value='Help' if handle.value==1 else 'About Viewer'
            return len(buf.value)
        api.GetMenuStringW.side_effect=label
        with patch.object(desktop.ctypes,'WinDLL',return_value=api,create=True), \
             patch('agent_goal.ask',return_value={'path':'File > Delete'}) as ask:
            self.assertIsNone(desktop.information_menu(None,'find version',lambda:{'handle':1},[],lambda:None))
            ask.assert_called_once()
            api.GetMenuItemRect.assert_not_called()
