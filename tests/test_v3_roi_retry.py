"""Same-image recovery coordinates, bounds, budget and one interpreter ownership."""
from runtime_paths import PI_DIR
from types import SimpleNamespace
from unittest.mock import Mock
import sys
import threading
import unittest
import numpy as np

sys.path.insert(0,str(PI_DIR.parent/'v3'))
from roi_retry import moving_roi,retry_rows
from single_model import SingleModelOwner
from fusion_hardware import FramePacket


def scene():
    base = np.full((120,160,3),100,np.uint8)
    image = base.copy()
    image[25:85,45:105] = np.random.default_rng(9).integers(20,235,(60,60,3),dtype=np.uint8)
    return base,image


class RetryTest(unittest.TestCase):
    def test_static_background_does_not_start_crop_inference(self):
        base,_ = scene()
        detector = Mock()
        rows,attempted,bounds = retry_rows(detector,base,base,[],['product','tay'])
        self.assertFalse(attempted)
        self.assertIsNone(bounds)
        detector.detect.assert_not_called()

    def test_strong_first_image_avoids_extra_invoke(self):
        base,image = scene()
        detector = Mock()
        full = [((45,25,60,60),0,.9)]
        rows,attempted,_ = retry_rows(detector,image,base,full,['product','tay'])
        self.assertEqual(rows,tuple(full))
        self.assertFalse(attempted)
        detector.detect.assert_not_called()

    def test_crop_boxes_are_mapped_to_original_and_duplicate_object_is_merged(self):
        base,image = scene()
        bounds,_,_ = moving_roi(image,base)
        left,top,right,bottom = bounds
        detector = Mock()
        detector.detect.return_value = [((45-left,25-top,60,60),0,.92)]
        rows,attempted,_ = retry_rows(detector,image,base,[((45,25,60,60),0,.59)],['product','tay'])
        self.assertTrue(attempted)
        self.assertEqual(rows,(((45,25,60,60),0,.92),))
        self.assertEqual(detector.detect.call_args.args[0].shape,(bottom-top,right-left,3))

    def test_weak_crop_and_hand_class_do_not_lower_acceptance_threshold(self):
        base,image = scene()
        left,top,_,_ = moving_roi(image,base)[0]
        detector = Mock()
        detector.detect.return_value = [((45-left,25-top,60,60),0,.84),((45-left,25-top,60,60),1,.99)]
        rows,attempted,_ = retry_rows(detector,image,base,[],['product','tay'])
        self.assertTrue(attempted)
        self.assertFalse(rows)

    def test_multiple_strong_crop_objects_are_preserved_for_conflict_guard(self):
        base,image = scene()
        left,top,_,_ = moving_roi(image,base)[0]
        detector = Mock()
        detector.detect.return_value = [((45-left,25-top,28,60),0,.92),((77-left,25-top,28,60),2,.94)]
        rows,attempted,_ = retry_rows(detector,image,base,[],['product','tay','other'])
        self.assertTrue(attempted)
        self.assertEqual(len(rows),2)

    def test_owner_caches_same_frame_retry_and_honors_turn_budget_and_token(self):
        base,image = scene()
        invoked = []
        class Detector:
            input_size,input_info = 320,{}
            def detect(self,frame):
                invoked.append((frame.shape,threading.get_ident()))
                if frame.shape==image.shape:
                    return [((45,25,60,60),0,.59)]
                left,top,_,_ = moving_roi(image,base)[0]
                return [((45-left,25-top,60,60),0,.92)]
        owner = SingleModelOwner(Detector,['product','tay'],selected_only=True,appearance_live=True,crop_retries=1)
        self.addCleanup(owner.close)
        before = FramePacket(0,9.5,base)
        camera = SimpleNamespace(window=lambda start,end:[before] if start<=before.stamp<=end else [])
        owner.bind(camera,camera,None)
        owner.begin_live(10.,1)
        packet = FramePacket(1,10.2,image)
        owner.detect(image)  # Original result already cached from an earlier live invoke.
        rows = owner.submit_buffer(packet,'cart',1).result(timeout=2)
        self.assertEqual(rows[0][2],.92)
        count = len(invoked)
        self.assertEqual(owner.submit_buffer(packet,'cart',1).result(timeout=2),rows)
        self.assertEqual(len(invoked),count)
        second = FramePacket(2,10.4,image.copy())
        self.assertEqual(owner.submit_buffer(second,'gate',1).result(timeout=2)[0][2],.59)
        self.assertEqual(owner.crop_used,1)
        owner.begin_live(11.,2)
        self.assertEqual(owner.crop_used,0)
        self.assertEqual(owner.submit_buffer(FramePacket(3,11.1,image.copy()),'gate',1).result(timeout=2)[0][2],.59)
        self.assertEqual(owner.crop_used,0)  # Old-turn request cannot spend the new turn's budget.
        self.assertEqual(len({thread for _,thread in invoked}),1)


if __name__ == '__main__':
    unittest.main()
