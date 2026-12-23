from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def round_amount(x):
    try:
        raw=str(x if x is not None else '').strip()
        if isinstance(x,(int,float,Decimal)) and not isinstance(x,bool):value=Decimal(raw)
        else:
            if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?',raw):
                raise ValueError('金額格式不正確，請輸入數字，例如 2000 或 2,000')
            value=Decimal(raw.replace(',',''))
        return int(value.to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation,ValueError,TypeError,OverflowError):
        raise ValueError('金額格式不正確，請輸入數字，例如 2000 或 2,000')


class LedgerCapError(ValueError):
    def __init__(self,label,deficit,detail='',problem='不夠用'):
        self.label=label;self.deficit=round_amount(deficit)
        if '科目' in label:advice='可先從同單位同屬性的其他科目流用，或調整金額與規劃流出。'
        elif '同單位同屬性' in label:advice='可先從其他單位流用進來，或調整金額與規劃流出。'
        elif '單位' in label:advice='請調整流出單位或金額，以符合單位額度。'
        elif '經費類別' in label:advice='請調整經費類別預算或本次金額。'
        else:advice='請調整專案預算或本次金額。'
        state='';custom_advice=''
        if detail:
            parts=[part.strip() for part in detail.split('。') if part.strip()]
            if parts and parts[0].startswith(('這次','本次','本批','本列')):state=parts.pop(0)+'。'
            if parts:custom_advice='。'.join(parts)+'。'
        super().__init__(f'{label}{problem}，還差 {self.deficit:,} 元。{state}{custom_advice or advice}')


def cap_state(db,pid):
    balances={}
    inbound_owner={}
    inbound_combo={}
    for item in totals(db,pid):
        owner=item['owner']
        combo=(owner,item['source'],item['category'])
        for key in (('project',),('source',item['source']),('owner',owner),('combo',*combo)):
            balances[key]=balances.get(key,0)+item['available_balance']
        inbound_owner[owner]=inbound_owner.get(owner,0)+item['planned_inbound']
        inbound_combo[combo]=inbound_combo.get(combo,0)+item['planned_inbound']
    return {'balances':balances,'inbound_owner':inbound_owner,'inbound_combo':inbound_combo}


class ExpenseCapRoom:
    def __init__(self,project,source,owner,combo):
        self.project=project
        self.source=source
        self.owner=owner
        self.combo=combo

    def release(self,owner,source,category,amount):
        self.project+=amount
        self.source[source]=self.source.get(source,0)+amount
        self.owner[owner]=self.owner.get(owner,0)+amount
        combo=(owner,source,category)
        self.combo[combo]=self.combo.get(combo,0)+amount

    def take(self,owner,source,category,amount):
        self.project-=amount
        self.source[source]=self.source.get(source,0)-amount
        self.owner[owner]=self.owner.get(owner,0)-amount
        combo=(owner,source,category)
        self.combo[combo]=self.combo.get(combo,0)-amount

def expense_cap_room(db,pid):
    project=db.execute('SELECT total_budget FROM projects WHERE id=?',(pid,)).fetchone()
    items=totals(db,pid)
    project_limit=min(round_amount(project['total_budget']),sum(item['budget'] for item in items))
    source={};owner={};combo={};spent=0
    for item in items:
        source[item['source']]=source.get(item['source'],0)+item['budget']
        owner[item['owner']]=owner.get(item['owner'],0)+item['budget']
        key=(item['owner'],item['source'],item['category'])
        combo[key]=combo.get(key,0)+item['budget']
    for row in db.execute('SELECT owner,source,category,SUM(amount) total FROM expenses WHERE project_id=? AND voided=0 GROUP BY owner,source,category',(pid,)):
        amount=round_amount(row['total']);spent+=amount
        source[row['source']]=source.get(row['source'],0)-amount
        owner[row['owner']]=owner.get(row['owner'],0)-amount
        key=(row['owner'],row['source'],row['category'])
        combo[key]=combo.get(key,0)-amount
    return ExpenseCapRoom(project_limit-spent,source,owner,combo)


def check_expense_room(room,owner,source,category,amount,*,prefix='',detail=''):
    combo=(owner,source,category)
    checks=(('全專案控管額度',room.project),
            (f'經費類別「{source}」控管額度',room.source.get(source,0)),
            (f'單位「{owner}」控管額度',room.owner.get(owner,0)),
            (f'同單位同屬性「{owner}／{source}／{category}」',room.combo.get(combo,0)))
    for label,left in checks:
        if amount<=left:continue
        raise LedgerCapError(prefix+label,amount-left,detail)


def expense_subject_overspend(db,pid,item_id,amount,*,old_item_id=None,old_amount=0,old_confirmed=False):
    item=next((row for row in totals(db,pid) if row['id']==item_id),None)
    if not item:return {'available':0,'excess':max(0,amount),'company_after':-amount}
    released=old_amount if old_item_id==item_id else 0
    available=item['available_balance']+released
    confirmed_released=released if old_confirmed else 0
    return {'available':available,'excess':max(0,amount-available),
            'company_after':item['company_balance']+confirmed_released-amount}


def batch_subject_overdraws(db,pid,batch_id,submitted_date):
    if not submitted_date or submitted_date>date.today().isoformat():return []
    batch=db.execute('SELECT submitted_date FROM reimbursement_batches WHERE id=? AND project_id=?',(batch_id,pid)).fetchone()
    before=batch['submitted_date'] or ''
    was_confirmed=bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}',before) and before<=date.today().isoformat())
    items={item['id']:item for item in totals(db,pid)}
    affected={}
    for row in db.execute('SELECT budget_item_id,voucher_date FROM expenses WHERE project_id=? AND batch_id=? AND voided=0',(pid,batch_id)):
        if not row['voucher_date'] or was_confirmed:continue
        item=items.get(row['budget_item_id'])
        if item and item['available_balance']<0:
            affected[item['id']]={'subject':item['subject'],'excess':-item['available_balance']}
    return list(affected.values())


def validate_ledger_caps(db,pid):
    issue=check_ledger_caps(db,pid)
    if issue:raise issue['error']


def ledger_cap_balances(db,pid):
    return cap_state(db,pid)['balances']


def execution_ratio(spent,budget):
    return abs(spent)/budget if budget>0 else None


def totals(db, project_id):
    # #205: codes live in budget_codes. A backup from before #205 is checked (restore) before it is upgraded,
    # so read the code only when the table exists.
    has_code_table=bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='budget_codes'").fetchone())
    code_select="COALESCE(bc.code,'')" if has_code_table else "''"
    code_join="""LEFT JOIN budget_codes bc ON bc.project_id=b.project_id AND bc.funding_source_id=b.funding_source_id
        AND bc.budget_attribute_id=b.budget_attribute_id AND bc.budget_subject_id=b.budget_subject_id""" if has_code_table else ''
    rows=db.execute(f"""
      SELECT b.*,{code_select} AS budget_code,fs.name AS source_label,u.name AS owner_label,bs.name AS subject_label,ba.name AS category_label,
        COALESCE((SELECT SUM(t.amount) FROM transfers t WHERE t.to_budget_item_id=b.id AND t.status='executed'),0) AS incoming,
        COALESCE((SELECT SUM(t.amount) FROM transfers t WHERE t.from_budget_item_id=b.id AND t.status='executed'),0) AS outgoing,
        COALESCE((SELECT SUM(t.amount) FROM transfers t WHERE t.from_budget_item_id=b.id AND t.status='planned'),0) AS reserved_out,
        COALESCE((SELECT SUM(t.amount) FROM transfers t
          WHERE t.project_id=b.project_id AND t.status='planned' AND t.amount>0
            AND t.from_budget_item_id IS NOT NULL AND t.source=b.source
            AND t.to_owner=b.owner AND t.to_category=b.category AND t.to_subject=b.subject
            AND t.to_owner<>'' AND t.to_category<>'' AND t.to_subject<>''),0) AS planned_inbound,
        COALESCE((SELECT SUM(e.amount) FROM expenses e WHERE e.budget_item_id=b.id AND e.voided=0),0) AS spent,
        COALESCE((SELECT SUM(e.amount) FROM expenses e JOIN reimbursement_batches rb ON rb.id=e.batch_id WHERE e.budget_item_id=b.id AND e.voided=0 AND rb.submitted_date<>'' AND date(rb.submitted_date)=rb.submitted_date AND rb.submitted_date<=date('now','localtime') AND e.voucher_date<>'' AND date(e.voucher_date)=e.voucher_date),0) AS confirmed_spent
      FROM budget_items b
      LEFT JOIN funding_sources fs ON fs.id=b.funding_source_id
      LEFT JOIN units u ON u.id=b.unit_id
      LEFT JOIN budget_subjects bs ON bs.id=b.budget_subject_id
      LEFT JOIN budget_attributes ba ON ba.id=b.budget_attribute_id
      {code_join}
      WHERE b.project_id=? ORDER BY source_label,subject_label,owner_label
    """,(project_id,)).fetchall()
    result=[]
    for row in rows:
        item=dict(row); item['source']=item.pop('source_label') or item['source']; item['owner']=item.pop('owner_label') or item['owner']; item['subject']=item.pop('subject_label') or item['subject']; item['category']=item.pop('category_label') or item['category']
        item['incoming']=round_amount(item['incoming']); item['outgoing']=round_amount(item['outgoing']); item['spent']=round_amount(item['spent'])
        for field in ('reserved_out','planned_inbound','confirmed_spent'):
            item[field]=round_amount(item[field])
        item['pending_spent']=item['spent']-item['confirmed_spent']
        item['company_budget']=round_amount(item['initial'])+item['incoming']-item['outgoing']
        item['company_balance']=item['company_budget']-item['confirmed_spent']
        item['incoming']+=item['planned_inbound']
        item['outgoing']+=item['reserved_out']
        item['budget']=round_amount(item['initial'])+item['incoming']-item['outgoing']
        item['balance']=item['available_balance']=item['budget']-item['spent']
        item['transfer_room']=max(0,item['available_balance'])
        item['rate']=execution_ratio(item['spent'],item['budget'])
        result.append(item)
    return result


def check_ledger_caps(db, pid, scope='all', *, owner=None, source=None, category=None,
                      levels=None, labels=None, detail='', project_limit=None):
    """Return the first cap failure in the requested scope, or None.

    scope selects an exact cap ('combo', 'owner', 'source', 'project') or all
    caps. levels can order several affected caps without inspecting unrelated
    combinations. The returned exception preserves the existing message.
    """
    balances=ledger_cap_balances(db,pid)
    if project_limit is not None:
        balances[('project',)]=min(balances.get(('project',),0),project_limit-sum(item['spent'] for item in totals(db,pid)))
    if levels is not None:
        keys=[]
        for level in levels:
            if level=='project':keys.append(('project',))
            elif level=='source':keys.append(('source',source))
            elif level=='owner':keys.append(('owner',owner))
            elif level=='combo':keys.append(('combo',owner,source,category))
    elif scope=='all':
        keys=sorted((key for key in balances if key[0]=='combo'))
        keys+=sorted((key for key in balances if key[0]=='owner'))
        keys+=sorted((key for key in balances if key[0]=='source'))
        keys.append(('project',))
    elif scope=='project':keys=[('project',)]
    elif scope=='source':keys=[('source',source)]
    elif scope=='owner':keys=[('owner',owner)]
    elif scope=='combo':keys=[('combo',owner,source,category)]
    else:raise ValueError('未知的額度檢查範圍')
    labels=labels or {}
    for key in keys:
        balance=balances.get(key,0)
        if balance>=0:continue
        level=key[0]
        default={'project':'全專案','source':'經費類別「{}」',
                 'owner':'單位「{}」','combo':'同單位同屬性「{}／{}／{}」'}[level].format(*key[1:])
        label=labels.get(level,default)
        error=LedgerCapError(label,-balance,detail)
        return {'level':level,'combination':key[1:],'deficit':-balance,
                'message':str(error),'error':error}
    return None
