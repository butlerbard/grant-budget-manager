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


def same_unit_inbound(db,pid):
    """Reserved same-unit planned inflow per target item key (source,owner,category,subject)."""
    result={}
    for r in db.execute("""SELECT source,from_owner,from_category,TRIM(COALESCE(to_subject,'')) to_subject,
        COALESCE(to_category,'') to_category,amount FROM transfers WHERE project_id=? AND status='planned'
        AND from_budget_item_id IS NOT NULL AND amount>0 AND COALESCE(to_owner,'')=from_owner""",(pid,)):
        if not r['to_subject'] or r['to_category']!=r['from_category']:continue
        key=(r['source'],r['from_owner'],r['from_category'],r['to_subject'])
        result[key]=result.get(key,0)+round_amount(r['amount'])
    return result


def covered_amount(planned_inbound,balance):
    """#191: the part of same-unit planned inflow that only covers spending already over the subject budget."""
    return min(planned_inbound,max(0,-balance))


def planned_reservation_rows(db,pid):
    """Each reserved planned transfer with the amount its control group must hold.

    #191: a same-unit plan whose target subject is already overspent holds only the
    part above that overspend; the overspend is already counted in the group.
    """
    items={(x['source'],x['owner'],x['category'],x['subject']):x for x in totals(db,pid)}
    left={key:max(0,-item['balance']) for key,item in items.items()}
    rows=[]
    for r in db.execute("""SELECT id,from_owner,source,from_category,from_subject,COALESCE(to_owner,'') to_owner,
        COALESCE(to_category,'') to_category,TRIM(COALESCE(to_subject,'')) to_subject,amount FROM transfers
        WHERE project_id=? AND status='planned' AND from_budget_item_id IS NOT NULL AND amount>0 ORDER BY id""",(pid,)):
        amount=round_amount(r['amount']);covered=0
        if r['to_owner']==r['from_owner'] and r['to_subject'] and r['to_category']==r['from_category']:
            key=(r['source'],r['to_owner'],r['to_category'],r['to_subject'])
            if key in left:covered=min(amount,left[key]);left[key]-=covered
        rows.append({**dict(r),'amount':amount,'covered':covered,'held':amount-covered})
    return rows


def cross_unit_reservations(db,pid):
    owner={};combo={}
    for r in planned_reservation_rows(db,pid):
        if r['to_owner']!=r['from_owner']:owner[r['from_owner']]=owner.get(r['from_owner'],0)+r['amount']
        key=(r['from_owner'],r['source'],r['from_category']);combo[key]=combo.get(key,0)+r['held']
    return owner,combo


def expense_dates_incomplete(row):
    """An unvoided expense needs provisional funding until both dates exist."""
    return not row.get('voided') and (not row.get('batch_id') or not row.get('submitted_date') or not row.get('voucher_date'))


def transfer_supports_undated(row):
    return (row.get('status')=='planned' and round_amount(row.get('amount') or 0)>0
            and row.get('from_budget_item_id') is not None and bool(str(row.get('to_owner') or '').strip())
            and bool(str(row.get('to_category') or '').strip()) and bool(str(row.get('to_subject') or '').strip())
            and row.get('to_owner')!=row.get('from_owner'))


def eligible_planned_inbound(db,pid):
    """owner/combo: cross-unit planned inbound that may fund undated expenses.
    subject: every reserved planned inbound (same unit included), for the planning display only."""
    owner={};combo={};subject={}
    for row in db.execute("""SELECT source,from_owner,to_owner,to_category,to_subject,amount
        FROM transfers WHERE project_id=? AND status='planned' AND amount>0
        AND from_budget_item_id IS NOT NULL AND TRIM(COALESCE(to_owner,''))<>''
        AND TRIM(COALESCE(to_category,''))<>'' AND TRIM(COALESCE(to_subject,''))<>''""",(pid,)):
        amount=round_amount(row['amount'])
        item_key=(row['source'],row['to_owner'],row['to_category'],row['to_subject'])
        subject[item_key]=subject.get(item_key,0)+amount
        if row['to_owner']==row['from_owner']:continue
        key=(row['to_owner'],row['source'],row['to_category'])
        owner[row['to_owner']]=owner.get(row['to_owner'],0)+amount
        combo[key]=combo.get(key,0)+amount
    return owner,combo,subject


def undated_expense_amounts(db,pid):
    owner={};combo={}
    for row in db.execute("""SELECT e.owner,e.source,e.category,SUM(e.amount) amount
        FROM expenses e LEFT JOIN reimbursement_batches b ON b.id=e.batch_id
        WHERE e.project_id=? AND e.voided=0 AND
          (e.batch_id IS NULL OR b.id IS NULL OR COALESCE(b.submitted_date,'')=''
           OR COALESCE(e.voucher_date,'')='')
        GROUP BY e.owner,e.source,e.category""",(pid,)):
        amount=round_amount(row['amount']);key=(row['owner'],row['source'],row['category'])
        owner[row['owner']]=owner.get(row['owner'],0)+amount
        combo[key]=combo.get(key,0)+amount
    return owner,combo


def cap_state(db,pid):
    items=totals(db,pid);owner_reserved,combo_reserved=cross_unit_reservations(db,pid)
    inbound_owner,inbound_combo,inbound_subject=eligible_planned_inbound(db,pid)
    undated_owner,undated_combo=undated_expense_amounts(db,pid)
    base={}
    for item in items:
        value=item['budget']-item['spent']
        for key in (('project',),('source',item['source']),('owner',item['owner']),
                    ('combo',item['owner'],item['source'],item['category'])):
            base[key]=base.get(key,0)+value
    for name,amount in owner_reserved.items():
        key=('owner',name)
        if key in base:base[key]-=amount
    for group,amount in combo_reserved.items():
        key=('combo',*group)
        if key in base:base[key]-=amount
    balances=base.copy()
    for key in list(balances):
        if key[0]=='owner':balances[key]+=min(inbound_owner.get(key[1],0),undated_owner.get(key[1],0))
        elif key[0]=='combo':balances[key]+=min(inbound_combo.get(key[1:],0),undated_combo.get(key[1:],0))
    return {'base':base,'balances':balances,'inbound_owner':inbound_owner,'inbound_combo':inbound_combo,
            'inbound_subject':inbound_subject,'undated_owner':undated_owner,'undated_combo':undated_combo,
            'owner_reserved':owner_reserved,'combo_reserved':combo_reserved}


def planned_reservation_message(db,pid,combo,book_balance,reserved,action='核銷'):
    owner,source,category=combo
    items=[item for item in totals(db,pid) if (item['owner'],item['source'],item['category'])==combo]
    group_budget=sum(item['budget'] for item in items)
    confirmed=sum(item['confirmed_spent'] for item in items)
    pending=sum(item['pending_spent'] for item in items)
    plans=[row for row in planned_reservation_rows(db,pid) if row['held']>0 and (row['from_owner'],row['source'],row['from_category'])==combo]
    sources=[]
    for row in plans:
        target='／'.join((row['to_owner'] or '單位未指定',row['to_category'] or '屬性未指定',row['to_subject'] or '科目未指定'))
        part=f"（另 {row['covered']:,} 元補已超支，不需保留）" if row['covered'] else ''
        sources.append(f"{row['from_subject']} → {target} {row['held']:,} 元{part}")
    sources='、'.join(sources)
    detail=f'規劃流出共 {reserved:,} 元' + (f'，來源：{sources}。' if sources else '。')
    return f'同單位同屬性「{owner}／{source}／{category}」可用 {max(0,book_balance-reserved):,} 元（預算 {group_budget:,}－已核銷 {confirmed:,}－待核銷 {pending:,}－規劃流出 {reserved:,}）。{detail}如需動用，請先調整相關規劃。'


class ExpenseCapRoom:
    def __init__(self,project,source,owner,combo,combo_reserved,inbound_owner,inbound_combo,undated_owner,undated_combo):
        self.project=project
        self.source=source
        self.owner=owner
        self.combo=combo
        self.combo_reserved=combo_reserved
        self.inbound_owner=inbound_owner
        self.inbound_combo=inbound_combo
        self.undated_owner=undated_owner
        self.undated_combo=undated_combo
        self.item_balance={}
        self.same_inbound={}

    def covered_change(self,owner,source,category,subject,amount):
        """#191: change in covered same-unit inflow when amount more is spent on the subject."""
        if not subject:return 0
        key=(source,owner,category,subject);inbound=self.same_inbound.get(key,0)
        if not inbound:return 0
        balance=self.item_balance.get(key,0)
        return covered_amount(inbound,balance-amount)-covered_amount(inbound,balance)

    def _move_item(self,owner,source,category,subject,amount):
        combo=(owner,source,category)
        self.combo[combo]=self.combo.get(combo,0)+self.covered_change(owner,source,category,subject,amount)
        if subject:
            key=(source,owner,category,subject);self.item_balance[key]=self.item_balance.get(key,0)-amount

    def release(self,owner,source,category,amount,dates_incomplete=False,subject=''):
        self._move_item(owner,source,category,subject,-amount)
        self.project+=amount
        self.source[source]=self.source.get(source,0)+amount
        self.owner[owner]=self.owner.get(owner,0)+amount
        combo=(owner,source,category)
        self.combo[combo]=self.combo.get(combo,0)+amount
        if dates_incomplete:
            self.undated_owner[owner]=self.undated_owner.get(owner,0)-amount
            self.undated_combo[combo]=self.undated_combo.get(combo,0)-amount

    def take(self,owner,source,category,amount,dates_incomplete=False,subject=''):
        self._move_item(owner,source,category,subject,amount)
        self.project-=amount
        self.source[source]=self.source.get(source,0)-amount
        self.owner[owner]=self.owner.get(owner,0)-amount
        combo=(owner,source,category)
        self.combo[combo]=self.combo.get(combo,0)-amount
        if dates_incomplete:
            self.undated_owner[owner]=self.undated_owner.get(owner,0)+amount
            self.undated_combo[combo]=self.undated_combo.get(combo,0)+amount

    def owner_after(self,owner,amount,dates_incomplete):
        undated=self.undated_owner.get(owner,0)+(amount if dates_incomplete else 0)
        return self.owner.get(owner,0)-amount+min(self.inbound_owner.get(owner,0),undated)

    def combo_after(self,combo,amount,dates_incomplete,subject=''):
        undated=self.undated_combo.get(combo,0)+(amount if dates_incomplete else 0)
        covered=self.covered_change(*combo,subject,amount)
        return self.combo.get(combo,0)-amount+covered+min(self.inbound_combo.get(combo,0),undated)


def expense_cap_room(db,pid):
    project=db.execute('SELECT total_budget FROM projects WHERE id=?',(pid,)).fetchone()
    initial=sum(round_amount(row['initial']) for row in db.execute('SELECT initial FROM budget_items WHERE project_id=?',(pid,)))
    project_limit=min(round_amount(project['total_budget']),initial)
    source={row['source']:round_amount(row['total']) for row in db.execute('SELECT source,SUM(initial) total FROM budget_items WHERE project_id=? GROUP BY source',(pid,))}
    owner={};combo={}
    for item in totals(db,pid):
        owner[item['owner']]=owner.get(item['owner'],0)+item['budget']
        key=(item['owner'],item['source'],item['category'])
        combo[key]=combo.get(key,0)+item['budget']
    owner_reserved,combo_reserved=cross_unit_reservations(db,pid)
    for key,amount in owner_reserved.items():owner[key]=owner.get(key,0)-amount
    for key,amount in combo_reserved.items():combo[key]=combo.get(key,0)-amount
    spent=0
    for row in db.execute('SELECT owner,source,category,SUM(amount) total FROM expenses WHERE project_id=? AND voided=0 GROUP BY owner,source,category',(pid,)):
        amount=round_amount(row['total']);spent+=amount
        source[row['source']]=source.get(row['source'],0)-amount
        owner[row['owner']]=owner.get(row['owner'],0)-amount
        key=(row['owner'],row['source'],row['category'])
        combo[key]=combo.get(key,0)-amount
    inbound_owner,inbound_combo,_=eligible_planned_inbound(db,pid)
    undated_owner,undated_combo=undated_expense_amounts(db,pid)
    room=ExpenseCapRoom(project_limit-spent,source,owner,combo,combo_reserved,
                        inbound_owner,inbound_combo,undated_owner,undated_combo)
    room.item_balance={(x['source'],x['owner'],x['category'],x['subject']):x['balance'] for x in totals(db,pid)}
    room.same_inbound=same_unit_inbound(db,pid)
    return room


def check_expense_room(db,pid,room,owner,source,category,amount,*,dates_incomplete=False,prefix='',detail='',planned_prefix='',subject=''):
    combo=(owner,source,category)
    checks=(('全專案控管額度',room.project),
            (f'經費類別「{source}」控管額度',room.source.get(source,0)),
            (f'單位「{owner}」控管額度',room.owner_after(owner,amount,dates_incomplete)+amount),
            (f'同單位同屬性「{owner}／{source}／{category}」',room.combo_after(combo,amount,dates_incomplete,subject)+amount))
    for level,(label,left) in enumerate(checks):
        if amount<=left:continue
        if level==3:
            reserved=room.combo_reserved.get(combo,0)
            if reserved and amount<=left+reserved:
                raise ValueError(planned_prefix+planned_reservation_message(db,pid,combo,left+reserved,reserved))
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


def validate_reserved_funding(db,pid):
    for item in totals(db,pid):
        # 審查修正（2026-12-12）：登錄日期在未來、日期完整的核銷，到期就會變成已核銷；先一併扣除，避免到期後吃掉規劃流出保留的錢。
        room=item['company_balance']-round_amount(item.get('scheduled_spent') or 0)
        if item['reserved_out']>0 and item['reserved_out']>room:
            raise LedgerCapError(f'科目「{item["subject"]}」扣掉已核銷後',item['reserved_out']-room,'請先調整規劃流用，或確認未來登錄日期的核銷。',problem='不足以保留規劃流出')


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
        COALESCE((SELECT SUM(e.amount) FROM expenses e WHERE e.budget_item_id=b.id AND e.voided=0),0) AS spent,
        COALESCE((SELECT SUM(e.amount) FROM expenses e JOIN reimbursement_batches rb ON rb.id=e.batch_id WHERE e.budget_item_id=b.id AND e.voided=0 AND rb.submitted_date<>'' AND date(rb.submitted_date)=rb.submitted_date AND rb.submitted_date<=date('now','localtime') AND e.voucher_date<>'' AND date(e.voucher_date)=e.voucher_date),0) AS confirmed_spent,
        COALESCE((SELECT SUM(e.amount) FROM expenses e JOIN reimbursement_batches rb ON rb.id=e.batch_id WHERE e.budget_item_id=b.id AND e.voided=0 AND rb.submitted_date<>'' AND date(rb.submitted_date)=rb.submitted_date AND rb.submitted_date>date('now','localtime') AND e.voucher_date<>'' AND date(e.voucher_date)=e.voucher_date),0) AS scheduled_spent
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
        item['reserved_out']=round_amount(item['reserved_out']); item['confirmed_spent']=round_amount(item.get('confirmed_spent',0)); item['pending_spent']=item['spent']-item['confirmed_spent']; item['budget']=round_amount(item['initial'])+item['incoming']-item['outgoing']; item['balance']=item['budget']-item['spent']; item['company_balance']=item['budget']-item['confirmed_spent']; item['available_balance']=item['balance']-item['reserved_out']; item['transfer_room']=item['company_balance']-item['reserved_out']; item['rate']=execution_ratio(item['spent'],item['budget'])
        result.append(item)
    apply_planned_cover(db,project_id,result)
    return result


def apply_planned_cover(db,pid,items):
    """#196: planned inflow that only fills a subject's existing overspend is credited back to that subject.

    The overspend is already in the book balance and the outflow side already deducts the plan,
    so without this credit every subtotal counts the same money twice. The credit never lifts a
    subject above 0. Same-unit plans follow #191; cross-unit plans count only as far as the inflow
    group's undated expenses, as the ledger allows (#174)."""
    by_key={(x['source'],x['owner'],x['category'],x['subject']):x for x in items}
    same={};cross={}
    for r in db.execute("""SELECT source,from_owner,COALESCE(from_category,'') from_category,
        TRIM(COALESCE(to_owner,'')) to_owner,TRIM(COALESCE(to_category,'')) to_category,
        TRIM(COALESCE(to_subject,'')) to_subject,amount FROM transfers WHERE project_id=? AND status='planned'
        AND from_budget_item_id IS NOT NULL AND amount>0""",(pid,)):
        if not r['to_owner'] or not r['to_category'] or not r['to_subject']:continue
        key=(r['source'],r['to_owner'],r['to_category'],r['to_subject'])
        if r['to_owner']==r['from_owner']:
            if r['to_category']!=r['from_category']:continue
            same[key]=same.get(key,0)+round_amount(r['amount'])
        else:cross[key]=cross.get(key,0)+round_amount(r['amount'])
    undated=undated_expense_amounts(db,pid)[1] if cross else {}
    for item in items:item['covered_in']=0;item['covered_cross']=0
    for key,item in by_key.items():
        left=max(0,-item['balance'])
        covered=min(same.get(key,0),left)
        item['covered_in']=covered
    for key,item in by_key.items():
        if key not in cross:continue
        left=max(0,-item['balance'])-item['covered_in']
        combo=(item['owner'],item['source'],item['category'])
        covered=max(0,min(cross[key],left,undated.get(combo,0)))
        if covered:undated[combo]=undated.get(combo,0)-covered
        item['covered_cross']=covered;item['covered_in']+=covered
    for item in items:item['available_balance']=item['balance']-item['reserved_out']+item['covered_in']

def check_ledger_caps(db, pid, scope='all', *, owner=None, source=None, category=None,
                      levels=None, labels=None, detail='', project_limit=None,
                      planned_action='核銷或流出'):
    """Return the first cap failure in the requested scope, or None.

    scope selects an exact cap ('combo', 'owner', 'source', 'project') or all
    caps. levels can order several affected caps without inspecting unrelated
    combinations. The returned exception preserves the existing message.
    """
    state=cap_state(db,pid);balances=state['balances'];combo_reserved=state['combo_reserved']
    if project_limit is not None:
        balances[('project',)]=project_limit-sum(item['spent'] for item in totals(db,pid))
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
        default={'project':'全專案','source':f'經費類別「{key[1]}」',
                 'owner':f'單位「{key[1]}」',
                 'combo':f'同單位同屬性「{key[1]}／{key[2]}／{key[3]}」'}[level]
        label=labels.get(level,default)
        error=LedgerCapError(label,-balance,detail)
        if level=='combo':
            combo=key[1:]
            reserved=combo_reserved.get(combo,0)
            book_balance=balance+reserved
            if reserved and book_balance>=0:
                error=ValueError(planned_reservation_message(db,pid,combo,book_balance,reserved,planned_action))
        return {'level':level,'combination':key[1:],'deficit':-balance,
                'message':str(error),'error':error}
    return None
