import io
import unittest
from unittest.mock import patch
import agent_goal as g
from openpyxl import Workbook,load_workbook

class Goals(unittest.TestCase):
    def test_read_complete_numeric_display(self):
        from PIL import Image
        from agent_desktop_workflow import numeric_readings
        with patch('agent_pixels.inspect',return_value=[{'text':'O1 : 23 : 4O.56'},{'text':'Room 2'}]):
            self.assertEqual(set(numeric_readings(Image.new('RGB',(250,250)))),{'01:23:40.56'})

    def test_visible_navigation_equivalence(self):
        from agent_desktop_workflow import navigation_match
        self.assertTrue(navigation_match('Currency Converter','Find the currency conversion view'))
        self.assertFalse(navigation_match('Currency Converter','Find cryptocurrency conversion'))
        self.assertFalse(navigation_match('Upload','Find Upload'))

    def test_arithmetic(self):
        b=Workbook()
        b.active.append(['Units','Rate'])
        b.active.append([12,5])
        buf=io.BytesIO()
        b.save(buf)
        plan=dict(operation='add',left='Units',right='Rate',new_header='Cost',sort_by='NONE',descending=False,freeze_header=True,style_header=True,filter_rows=True)
        with patch.object(g,'ask',return_value=plan):
            raw,_=g.spreadsheet(None,buf.getvalue(),'Add Cost as Units times Rate, freeze and highlight the header, enable filters')
        sheet=load_workbook(io.BytesIO(raw)).active
        self.assertEqual(sheet['C2'].value,'=A2*B2')
        self.assertEqual(sheet.freeze_panes,'A2')
        self.assertEqual(sheet.auto_filter.ref,'A1:C2')
        self.assertTrue(sheet['C1'].font.bold)

    def test_limits(self):
        for code in ('import sys;print(1)','print(open(1))','print([1][0])','print([x for x in [y for y in [2]]])','print(1**999999)'):
            with self.assertRaises(ValueError):
                g.check_program(code)

    def test_intents(self):
        self.assertEqual(g.intent('Read https://example.org'),'browse')
        self.assertEqual(g.intent('Edit my-file.xlsx'),'workbook')
        self.assertEqual(g.intent('Write and run code'),'program')
        self.assertIsNone(g.intent('Write and run code then upload'))

    def test_actual_stdout(self):
        import os
        if os.name!='nt':self.skipTest('Windows runtime')
        with patch.object(g,'ask',side_effect=[{'code':'print(sum([9,11]))'},{'correct':True,'reason':''}]):
            self.assertEqual(g.program(None,'Compute the sum',lambda:None)[1],'20')

    def test_reject_sequence_repeat(self):
        import os
        if os.name!='nt':self.skipTest('Windows runtime')
        with patch.object(g,'ask',return_value={'code':'print([1]*10)'}):
            with self.assertRaises(ValueError):
                g.program(None,'Compute the sum',lambda:None)

    def test_missing_metadata(self):
        with patch('agent_browser.AgentBrowser') as browser, patch.object(g,'ask',return_value=dict(quote='A sample',finding='Example',date='',title='A sample')):
            browser.return_value.execute.return_value=dict(url='https://example.org',text='A sample document dated 2020')
            with self.assertRaises(ValueError):
                g.browse(None,{'urls':['https://example.org']},'Find title and date',lambda:None,[])
            browser.return_value.close.assert_called_once()

class OutputGoals(unittest.TestCase):
    def test_label_scope(self):
        g.check_program('print("Average:",sum([1,2])/2)')
        for code in ['print("text")','x="text";print(x)','print(2,"text")','print("bad\\n",1)']:
            with self.assertRaises(ValueError):g.check_program(code)

    def test_scope_and_uncached_results(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            f=root/'data.xlsx'
            w=Workbook()
            w.active.append([2,5,'=A1*B1'])
            w.save(f)
            task=g.plan('Create memo.docx from data.xlsx',tmp)
            self.assertEqual(g.input_text(root,*task['inputs'][0]),'[[2, 5, 10]]')
            with self.assertRaises(ValueError):g.plan('Create ../memo.docx',tmp)
            (root/'memo.docx').touch()
            with self.assertRaises(ValueError):g.plan('Create memo.docx',tmp)
            f.write_bytes(b'changed')
            with self.assertRaises(ValueError):g.input_text(root,*task['inputs'][0])

    def test_unsafe_table(self):
        for data in ('A,B\n=1,2','A,B\n1'):
            with self.assertRaises(ValueError):g.csv_edit(None,data,'sort')
