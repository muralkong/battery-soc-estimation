import dataclasses
import unittest
from app import Measurement,Scenario,estimate,ocv_from_soc,soc_from_ocv,simulate,summarize


class SocTests(unittest.TestCase):
    def test_known_coulomb_count(self):
        config=Scenario(estimate_initial_soc_pct=50)
        rows=[Measurement(0,3,3.3),Measurement(3600,3,3.4)]
        result=estimate(rows,config)
        self.assertAlmostEqual(result[-1]['coulomb_soc_pct'],60)
        self.assertFalse(result[-1]['correction_applied'])

    def test_bias_accumulates_predictably(self):
        config=Scenario(estimate_initial_soc_pct=50,rest_current_threshold_a=.001)
        rows=[Measurement(0,.1,3.3,50),Measurement(3600,.1,3.3,50)]
        result=estimate(rows,config)
        self.assertAlmostEqual(result[-1]['coulomb_error_pp'],1/3)

    def test_ocv_inverse(self):
        for soc in (0,5,10,25,50,80,87,97,100):
            self.assertAlmostEqual(soc_from_ocv(ocv_from_soc(soc)),soc)

    def test_rest_correction_after_qualification(self):
        config=Scenario(estimate_initial_soc_pct=80,rest_min_s=300,rest_correction_gain=1)
        rows=[Measurement(t,0,ocv_from_soc(50),50) for t in range(0,601,10)]
        result=estimate(rows,config)
        self.assertFalse(result[29]['correction_applied'])
        self.assertTrue(result[30]['correction_applied'])
        self.assertAlmostEqual(result[-1]['corrected_soc_pct'],50)
        self.assertEqual(sum(row['correction_applied'] for row in result),1)

    def test_reference_labels_never_drive_estimation(self):
        config=Scenario(estimate_initial_soc_pct=80,rest_min_s=10,rest_correction_gain=1)
        rows=[Measurement(0,0,ocv_from_soc(50),0),Measurement(10,0,ocv_from_soc(50),0)]
        first=estimate(rows,config)
        second=estimate([dataclasses.replace(row,reference_soc_pct=100) for row in rows],config)
        self.assertEqual(first[-1]['corrected_soc_pct'],second[-1]['corrected_soc_pct'])
        self.assertNotEqual(first[-1]['corrected_error_pp'],second[-1]['corrected_error_pp'])

    def test_no_reference_means_no_fabricated_metrics(self):
        result=estimate([Measurement(0,1,3.3),Measurement(10,1,3.3)],Scenario())
        self.assertIsNone(summarize(result)['metrics']['corrected'])

    def test_seed_reproduces_trace(self):
        config=Scenario(duration_h=.1)
        self.assertEqual(simulate(config),simulate(config))

    def test_default_scenario_has_measured_improvement(self):
        config=Scenario()
        stats=summarize(estimate(simulate(config),config))
        self.assertEqual(stats['sample_count'],2881)
        self.assertEqual(stats['correction_events'],4)
        self.assertLess(stats['metrics']['corrected']['rmse_pp'],stats['metrics']['coulomb']['rmse_pp'])

    def test_invalid_time_and_configuration(self):
        with self.assertRaises(ValueError): estimate([Measurement(0,1,3.3),Measurement(0,1,3.3)],Scenario())
        with self.assertRaises(ValueError): simulate(Scenario(current_noise_std_a=-1))
        with self.assertRaises(ValueError): simulate(Scenario(capacity_ah=0))


if __name__=='__main__': unittest.main()
