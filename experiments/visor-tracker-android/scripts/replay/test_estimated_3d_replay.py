import unittest
import numpy as np
from estimated_3d_replay import measured_joint_ray


class JointRayTests(unittest.TestCase):
    def frame(self, depths):
        landmarks=np.zeros((21,3))
        pm=np.full((100,100,3),np.nan)
        for i,z in enumerate(depths):
            x=25+i*8
            landmarks[5+i,:2]=[x/99,50/99]
            pm[48:53,x-2:x+3,2]=z
        return landmarks,pm

    def test_measured_direction_is_not_forced_forward(self):
        lm,pm=self.frame([.55,.53,.51,.49])
        ray,info=measured_joint_ray(lm,pm,100,(100,100))
        self.assertIsNotNone(ray)
        self.assertLess(ray[1][2],0)
        self.assertAlmostEqual(np.linalg.norm(ray[1]),1)

    def test_inconsistent_depth_is_rejected(self):
        lm,pm=self.frame([.5,.52,1.5,1.55])
        ray,info=measured_joint_ray(lm,pm,100,(100,100))
        self.assertIsNone(ray)
        self.assertEqual(info["reason"],"inconsistent_joint_depth")

    def test_missing_joint_depth_does_not_create_a_ray(self):
        lm,pm=self.frame([.5,.52,.54,.56])
        pm[:,39:44,2]=np.nan
        ray,info=measured_joint_ray(lm,pm,100,(100,100))
        self.assertIsNone(ray)
        self.assertEqual(info["reason"],"joint_depth_missing")


if __name__=="__main__":
    unittest.main()
