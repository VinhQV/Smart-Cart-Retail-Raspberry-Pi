import json
from pathlib import Path
import sys
import tempfile
import unittest
from runtime_paths import PI_DIR

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from replay_clips import images


class ReplayImagesTest(unittest.TestCase):
    def test_only_recorded_existing_local_frames_are_read_and_limit_is_respected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event = root/'passage_1'
            event.mkdir()
            (root/'escape.jpg').write_bytes(b'image')
            (event/'frame.jpg').write_bytes(b'image')
            (event/'other.jpg').write_bytes(b'image')
            (event/'event.json').write_text(json.dumps(dict(frames=[
                dict(file='../escape.jpg'),dict(file='missing.jpg'),
                dict(file='frame.jpg',source='cart'),dict(file='other.jpg',source='gate')])))
            rows = list(images(root,1))
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0][1]['source'],'cart')
            self.assertEqual(rows[0][2],(event/'frame.jpg').resolve())


if __name__ == '__main__':
    unittest.main()
