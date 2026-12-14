"""額度計算單元測試（第 204 項步驟 2）：src/ledger.py 的金額規則。

測試名稱就是功能標籤，可用 -k 只跑相關的，例如：
  .venv-test\\Scripts\\python.exe -m unittest discover -s tests\\unit -k transfer
標籤：amount（金額格式）、balance（餘額計算）、expense（核銷額度）、transfer（流用額度）、planned（規劃中流用）、future（未來登錄日期）
"""
import unittest
from datetime import date, timedelta

from support import GuardRealDb, LedgerCase, ledger


def setUpModule():
    GuardRealDb.start()


def tearDownModule():
    GuardRealDb.finish()


TOMORROW = (date.today() + timedelta(days=1)).isoformat()
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


class AmountFormat(unittest.TestCase):
    def test_amount_accepts_plain_and_thousands(self):
        self.assertEqual(ledger.round_amount('2,000'), 2000)
        self.assertEqual(ledger.round_amount('2000'), 2000)
        self.assertEqual(ledger.round_amount(1999.5), 2000)
        self.assertEqual(ledger.round_amount('-0.5'), -1)  # 四捨五入遠離 0

    def test_amount_rejects_bad_format(self):
        for bad in ('1,00', 'abc', '', None, '1,0000', '2 000'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ledger.round_amount(bad)

    def test_amount_execution_ratio(self):
        self.assertEqual(ledger.execution_ratio(500, 1000), 0.5)
        self.assertIsNone(ledger.execution_ratio(100, 0))


class Balance(LedgerCase):
    def test_balance_budget_spent_and_available(self):
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 50000); self.budget('甲組', '雜支', 0)
        self.expense('甲組', '印刷費', 20000, self.batch('2026/03/01'))          # 已核銷
        self.expense('甲組', '印刷費', 10000, self.batch(''))                    # 待核銷（未填登錄日期）
        p = self.item('甲組', '印刷費')
        self.assertEqual((p['budget'], p['spent'], p['confirmed_spent'], p['pending_spent']), (50000, 30000, 20000, 10000))
        self.assertEqual((p['balance'], p['company_balance'], p['available_balance']), (20000, 30000, 20000))

    def test_balance_executed_transfer_moves_budget(self):
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 50000); self.budget('甲組', '雜支', 0)
        self.transfer('甲組', '印刷費', '甲組', '雜支', 15000, status='executed')
        self.assertEqual(self.item('甲組', '印刷費')['budget'], 35000)
        self.assertEqual(self.item('甲組', '雜支')['budget'], 15000)

    def test_balance_voided_expense_not_counted(self):
        self.project()
        self.budget('甲組', '印刷費', 1000)
        eid = self.expense('甲組', '印刷費', 400, self.batch(''))['id']
        self.act('expense_bulk_void', project_id=self.pid, ids=[eid], voided=True)
        self.assertEqual(self.item('甲組', '印刷費')['spent'], 0)

    def test_balance_planned_double_count_196(self):
        """#196：補超支的規劃流入加回，不重複扣。"""
        self.project(owners=('甲組', '乙組', '丙組'), subjects=('印刷費', '膳費', '雜支'), total=100000)
        for owner, subject, amount in (('甲組', '印刷費', 30000), ('甲組', '膳費', 0), ('乙組', '膳費', 0),
                                       ('乙組', '雜支', 5000), ('丙組', '膳費', 0), ('丙組', '雜支', 5000)):
            self.budget(owner, subject, amount)
        undated, dated = self.batch(''), self.batch('2026/03/01')
        self.expense('甲組', '膳費', 10000, undated); self.expense('乙組', '膳費', 3000, undated); self.expense('丙組', '膳費', 2000, dated)
        for to_owner, to_subject, amount in (('甲組', '膳費', 12000), ('乙組', '膳費', 3000), ('乙組', '雜支', 1000), ('丙組', '膳費', 2000)):
            self.transfer('甲組', '印刷費', to_owner, to_subject, amount)
        got = {k: (v['balance'], v['available_balance'], v['covered_in'], v['covered_cross']) for k, v in self.items().items()}
        self.assertEqual(got[('甲組', '印刷費')], (30000, 12000, 0, 0))
        self.assertEqual(got[('甲組', '膳費')], (-10000, 0, 10000, 0))
        self.assertEqual(got[('乙組', '膳費')], (-3000, 0, 3000, 3000))
        self.assertEqual(got[('乙組', '雜支')], (5000, 5000, 0, 0))
        self.assertEqual(got[('丙組', '膳費')], (-2000, -2000, 0, 0))   # 日期已填，不加回
        self.assertEqual(sum(v[1] for v in got.values()), 20000)


class ExpenseCap(LedgerCase):
    def test_expense_subject_overspend_backed_by_group(self):
        """同單位同屬性還有錢時，科目可超支（需確認）；超過整組則擋。"""
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 1000); self.budget('甲組', '雜支', 2000)
        b = self.batch('')
        self.expense('甲組', '印刷費', 2500, b)
        self.assertEqual(self.item('甲組', '印刷費')['balance'], -1500)
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('甲組', '印刷費', 501, b), overspend_confirmed=True))
        self.expense('甲組', '印刷費', 500, b)

    def test_expense_project_cap_is_smaller_of_total_and_initial(self):
        """專案總額 5,000，但預算明細只編 2,000：全專案上限以 2,000 計。"""
        self.project(total=5000, subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 1000); self.budget('甲組', '雜支', 1000)
        self.assertIn('預算明細合計超過專案總額', self.err('budget_save', data=dict(project_id=self.pid, source='補助款', owner='甲組',
                      subject='印刷費', category='業務費', initial=4001)) or '')
        b = self.batch('')
        self.expense('甲組', '印刷費', 1000, b)
        msg = self.err('expense_save', data=self.expense_data('甲組', '雜支', 1001, b), overspend_confirmed=True)
        self.assertIn('全專案', msg or '')
        self.expense('甲組', '雜支', 1000, b)

    def test_expense_cross_unit_plan_funds_undated_174(self):
        """跨單位規劃流入只支應日期未填齊的核銷：丙組雜支 3,000＋規劃支應 2,000，5,001 被擋。"""
        self.project(owners=('甲組', '丙組'), subjects=('印刷費', '膳費', '雜支'))
        self.budget('甲組', '印刷費', 30000); self.budget('丙組', '膳費', 0); self.budget('丙組', '雜支', 3000)
        self.transfer('甲組', '印刷費', '丙組', '膳費', 2000)
        undated = self.batch('')
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('丙組', '雜支', 5001, undated), overspend_confirmed=True))
        self.expense('丙組', '雜支', 5000, undated)

    def test_expense_planned_outflow_protected_191(self):
        """#191 回歸（#98）：規劃撥給講師費後，其他科目不能動用那筆錢。"""
        self.project(subjects=('雜支', '講師費', '印刷費'))
        self.budget('甲組', '雜支', 10000); self.budget('甲組', '講師費', 0); self.budget('甲組', '印刷費', 0)
        self.transfer('甲組', '雜支', '甲組', '講師費', 10000)
        b = self.batch('')
        self.assertIn('如需動用，請先調整相關規劃', self.err('expense_save', data=self.expense_data('甲組', '印刷費', 1, b), overspend_confirmed=True) or '')
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('甲組', '講師費', 10001, b), overspend_confirmed=True))
        self.expense('甲組', '講師費', 10000, b)


class TransferCap(LedgerCase):
    def setUp(self):
        super().setUp()
        self.project(subjects=('印刷費', '雜支'))
        self.budget('甲組', '印刷費', 50000); self.budget('甲組', '雜支', 0)
        self.expense('甲組', '印刷費', 20000, self.batch('2026/03/01'))
        self.expense('甲組', '印刷費', 10000, self.batch(''))

    def test_transfer_limit_is_available_balance_188(self):
        msg = '不能流出：最多 20,000 元'
        for status in ('planned', 'executed'):
            with self.subTest(status=status):
                self.assertIn(msg, self.err('transfer_save', data=self.transfer_data('甲組', '印刷費', '甲組', '雜支', 20001, status=status)) or '')
        self.transfer('甲組', '印刷費', '甲組', '雜支', 20000)
        self.assertEqual(self.item('甲組', '印刷費')['available_balance'], 0)

    def test_transfer_edit_adds_back_own_amount_188(self):
        tid = self.transfer('甲組', '印刷費', '甲組', '雜支', 20000).get('id')
        with self.db() as db:
            tid = tid or db.execute('SELECT MAX(id) FROM transfers').fetchone()[0]
        res = self.act('transfer_save', data=self.transfer_data('甲組', '印刷費', '甲組', '雜支', 20000, id=tid, note='編輯'))
        self.assertTrue(res.get('ok'), res)


class PlannedSameUnit(LedgerCase):
    def test_planned_cover_overspend_not_reserved_twice_191(self):
        self.project(owners=('丙單位',), subjects=('印刷費', '講座鐘點費', '膳費', '出席費', '雜支', '講師費'))
        for subject, amount in (('印刷費', 36900), ('講座鐘點費', 17846), ('膳費', 0), ('出席費', 0), ('雜支', 0), ('講師費', 0)):
            self.budget('丙單位', subject, amount)
        b = self.batch('')
        for subject, amount in (('膳費', 14400), ('出席費', 12000), ('雜支', 15157)):
            self.expense('丙單位', subject, amount, b)
        room = lambda: self.cap_base('combo', '丙單位', '補助款', '業務費')
        self.assertEqual(room(), 13189)
        self.assertIsNotNone(self.err('transfer_save', data=self.transfer_data('丙單位', '印刷費', '丙單位', '講師費', 13190)))
        self.assertIsNotNone(self.err('transfer_save', data=self.transfer_data('丙單位', '印刷費', '丙單位', '膳費', 27590)))
        self.transfer('丙單位', '印刷費', '丙單位', '膳費', 27589)
        self.assertEqual(room(), 0)
        self.transfer('丙單位', '講座鐘點費', '丙單位', '出席費', 12000)   # 純補超支，組可用 0 仍可存
        self.assertEqual(room(), 0)
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('丙單位', '雜支', 1, b)))
        self.assertIsNotNone(self.err('expense_save', data=self.expense_data('丙單位', '膳費', 13190, b)))
        self.expense('丙單位', '膳費', 13189, b)


class FutureDate(LedgerCase):
    def setUp(self):
        super().setUp()
        self.project(owners=('甲', '乙'), subjects=('A', 'B', 'C'), total=10000)
        self.budget('甲', 'A', 1000); self.budget('甲', 'B', 1000); self.budget('乙', 'C', 1000)
        self.transfer('甲', 'A', '乙', 'C', 600)

    def spend(self, amount, submitted):
        data = dict(project_id=self.pid, new_batch=dict(submitted_date=submitted, description='審查'), source='補助款',
                    owner='甲', subject='A', category='業務費', amount=amount, voucher_date=YESTERDAY)
        return self.err('expense_save', data=data, overspend_confirmed=True)

    def test_future_expense_cannot_eat_planned_reservation_200(self):
        self.assertIn('規劃流出', self.spend(500, YESTERDAY) or '')
        self.assertIn('規劃流出', self.spend(500, TOMORROW) or '')
        self.assertIsNone(self.spend(400, TOMORROW))
        self.assertIn('規劃流出', self.spend(100, TOMORROW) or '')
        a = self.item('甲', 'A')
        self.assertEqual((a['confirmed_spent'], a['scheduled_spent'], a['pending_spent']), (0, 400, 400))


if __name__ == '__main__':
    unittest.main()
