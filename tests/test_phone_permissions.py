import unittest
from assistant_commands import _can_use_paired_pc

def allowed(cfg, payload):
    return _can_use_paired_pc({'conversation_mode':'teacher', **cfg}, payload.get('phone', False))


class PhoneCommandPermissionTests(unittest.TestCase):
    def test_a_phone_cannot_drive_the_pc_unless_separately_allowed(self):
        off={'computer_control_enabled':False}
        on={'computer_control_enabled':True}
        self.assertFalse(allowed(off,{'phone':True}))
        self.assertFalse(allowed(on,{'phone':True}))
        self.assertTrue(allowed({**on,'phone_system_access_enabled':True},{'phone':True}))
        self.assertTrue(allowed(on,{}))

    def test_the_pc_keeps_computer_control_regardless_of_the_phone_setting(self):
        self.assertTrue(allowed({'computer_control_enabled':True,'phone_system_access_enabled':False},{'phone':False}))
        self.assertFalse(allowed({'computer_control_enabled':False,'phone_system_access_enabled':True},{'phone':True}))
