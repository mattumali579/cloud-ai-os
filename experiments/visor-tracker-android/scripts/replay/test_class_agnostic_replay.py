import unittest
import numpy as np
from class_agnostic_replay import box_iou, fixed_grid, candidate_from_mask


class CandidateTests(unittest.TestCase):
    def test_grid_independent_of_targets(self):
        self.assertEqual(len(fixed_grid(8)),64)
        self.assertEqual(fixed_grid(8)[0],(.0625,.0625))
        self.assertEqual(fixed_grid(8)[-1],(.9375,.9375))
        with self.assertRaises(ValueError):
            fixed_grid(0)

    def test_box_iou(self):
        self.assertAlmostEqual(box_iou([0,0,1,1],[.5,.5,1,1]),.25)
        self.assertEqual(box_iou(None,[0,0,1,1]),0)

    def test_mask_coordinate_mapping(self):
        mask=np.full((100,200),-1.0)
        mask[10:30,40:80]=1
        self.assertEqual(candidate_from_mask(mask,.9)["box"],[.2,.1,.4,.3])

    def test_reject_bad_candidate(self):
        self.assertIsNone(candidate_from_mask(np.ones((100,100)),.99))
        self.assertIsNone(candidate_from_mask(np.zeros((100,100)),.99))
        mask=np.zeros((100,100));mask[10:20,10:20]=1
        self.assertIsNone(candidate_from_mask(mask,.1))
        self.assertIsNone(candidate_from_mask(mask,float("nan")))


if __name__=="__main__":
    unittest.main()
