"""Hardware isolation and host/receiver synchronization using a stub probe."""
import hashlib
import json
import tempfile
import unittest
import sys
import shutil
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch, Mock
from bench.f103.stream import capture as cap, check


class ContinuousCaptureTests(unittest.TestCase):
    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.root = Path(place.name)
        for idx, folder in [(0, "f103-stream"),(-1,"f103-soak")]:
            target = self.root / "build" / folder
            target.mkdir(parents=True)
            shutil.copyfile(check.DATA / check.CASES[idx] / "firmware.bin", target/"firmware.bin")
        setting = patch.object(cap, "ROOT", self.root)
        setting.start()
        self.addCleanup(setting.stop)
        # Stand-in with valid vectors only for testing the host-side control
        # flow. CI also builds the actual RX-only image and previews its plan.
        ext = self.root/"build"/"f103-external"
        ext.mkdir()
        stub = bytearray((check.DATA/check.CASES[0]/"firmware.bin").read_bytes())
        stub[-1] ^= 1
        (ext/"firmware.bin").write_bytes(stub)
        digest = patch.object(cap, "EXTERNAL_IMAGE", hashlib.sha256(stub).hexdigest())
        digest.start()
        self.addCleanup(digest.stop)

    def test_external_rejects_stimulus_image(self):
        case, _ = cap.config("external", 115200, 32768, 1)
        for idx in (0, -1):
            local = (check.DATA/check.CASES[idx]/"firmware.bin").read_bytes()
            with self.assertRaisesRegex(ValueError, "reviewed build"):
                cap.plan(case, local, True, 60)
            with self.assertRaisesRegex(ValueError, "sender disagree"):
                cap.plan(case, local, False, 60)

    def test_preview_guards(self):
        with patch.object(cap,"execute",side_effect=AssertionError("probe accessed")):
            for source in ("local","external"):
                with self.subTest(source=source), redirect_stdout(StringIO()) as out:
                    cap.main([source])
                    text = out.getvalue()
                    self.assertIn("Preview only",text)
                    self.assertLess(text.index("WrongCore"),text.index("reset halt"))
                    self.assertLess(text.index("verify_image config"),text.index("resume "))
                    self.assertNotRegex(text,r"(?mi)^(flash|program|erase|mww 0x08)")
                    self.assertEqual("STREAM_READY" in text,source=="external")
                    self.assertIn("reset run",text)

    def test_no_silent_sender_or_abbreviation(self):
        with patch.object(cap,"execute",side_effect=AssertionError("probe accessed")):
            for args in [
                    ["external","--execute","--f103c8"],
                    ["external","--execute","--f103c8","--port","COM1"],
                    ["external","--execute","--f103c8","--port","COM5","--pa10-free"],
                    ["external","--execute","--f103c8","--port","COM5","--ticks","555"],
                    ["local","--execute","--f103c8"],
                    ["local","--execute","--pa10-free"],
                    ["local","--exec","--f103c8","--pa10-free"],
                    ["local","--execute","--f103c8","--pa10-free","--port","COM7"]]:
                with self.subTest(args=args),redirect_stderr(StringIO()),self.assertRaises((SystemExit,ValueError)):
                    cap.main(args)
            self.assertFalse((self.root/"build/stream-runs").exists())

    def test_soak_requires_fixed_image_and_plan(self):
        for source,baud,ticks in [("external",1000000,None),("local",115200,None),("local",1000000,65)]:
            with self.assertRaises(ValueError):
                cap.config(source,baud,cap.SOAK_BYTES,1,ticks)
        for name in check.CASES:
            where = check.DATA/name
            data = (where/"config.bin").read_bytes()
            _,_,baud,n,_,ticks,run,_ = check.CONFIG.unpack(data)
            self.assertEqual((name,data),cap.config("local",baud,n,run,ticks))
            image = (where/"firmware.bin").read_bytes()
            cap.plan(name,image,False,60)
            with self.assertRaises(ValueError):
                cap.plan(name,image[:-1]+bytes([image[-1]^1]),False,60)

    def test_ready_sends_once(self):
        script = ("import pathlib,time;print('STREAM_READY',flush=True);"
                  "print('STREAM_READY',flush=True);"
                  "p=pathlib.Path('host.json');\n"
                  "for i in range(100):\n"
                  " if p.exists():break\n"
                  " time.sleep(.01)\n"
                  "assert p.exists()\nprint('running')")
        sender = Mock(return_value={"host_complete":True,"board_verified":False})
        cap.execute([sys.executable,"-c",script],self.root,8,sender)
        sender.assert_called_once_with()
        self.assertFalse(json.loads((self.root/"host.json").read_bytes())["board_verified"])

    def test_no_ready_no_send(self):
        sender=Mock()
        with self.assertRaisesRegex(RuntimeError,"No board ready"):
            cap.execute([sys.executable,"-c","print('running')"],self.root,8,sender)
        sender.assert_not_called()

    def test_error_preserves_logs(self):
        sender=Mock(side_effect=RuntimeError("short write"))
        script="print('STREAM_READY',flush=True);print('running')"
        with self.assertRaisesRegex(RuntimeError,"short write"):
            cap.execute([sys.executable,"-c",script],self.root,8,sender)
        self.assertFalse(json.loads((self.root/"host.json").read_bytes())["host_complete"])
        self.assertIn("running",(self.root/"run.log").read_text())
        sender.assert_called_once_with()
