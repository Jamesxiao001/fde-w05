"""青禾 W05 客户扩展函数：身份依据、会员属性、联系限制。

规则来源（材料优先，均为本轮书面依据）：
- 03_身份关联与数据使用说明.md（下称“身份说明”）
- 04_运营对象核验说明.md（下称“核验说明”）
- 05_联系限制与建议说明.md（下称“限制说明”）
- data/coverage.json、06_输入与工程说明.md 第二、三节
- W04 cleaning_rules.yaml 的缺失值与等级映射规则

框架负责归组、统一 ID、订单归集和对象装载；这里只做业务判断。
"""
import unicodedata
from collections import defaultdict

from fde_product.w05.records import current_records, verify_basis

RULE_VERSION = 'qinghe-w05-rules-20261008.1'  # 身份规则版本不变；D 只改属性冲突呈现

MIGRATION = 'migration_records.csv'
REVIEW = 'account_review_records.csv'
OPS = 'operational_verification.csv'
SCOPE_CONFIRM = 'contact_scope_confirmation.csv'
DND = '小林工作账_勿扰名单.csv'
FOLLOWUP = '小林工作账_回访名单.csv'
CRM_MEMBERS = 'crm_member_export.csv'

# W04 已核定：这些值是缺失标记，不是姓名或手机号（cleaning_rules.yaml invalid_values）。
MISSING_MARKERS = {'', 'NULL', '-', '无'}
# W04 已核定的等级映射（cleaning_rules.yaml field_mapping.member.tier）。
TIER_MAP = {'普通': '普通', '银卡': '银卡', '金卡': '金卡', '1': '普通', '2': '银卡', '3': '金卡'}
# 限制说明第一节：明确文字对应的渠道。
TAG_SCOPES = (('请勿再联系', 'all'), ('勿打电话', 'telephone'), ('勿发短信', 'sms'))
TAG_DELIMITERS = [',', '，', ';', '；', '/', ' ', '\n', '\t']


# ---------------------------------------------------------------- 通用小工具

def _clean(value):
    """NFKC + 去首尾空白；W04 缺失标记返回 None。"""
    if value is None:
        return None
    text = unicodedata.normalize('NFKC', str(value)).strip()
    return None if text in MISSING_MARKERS else text


def _finding(record_id, source_file, source_row, reason, detail):
    return {'record_id': record_id, 'source_file': source_file, 'source_row': source_row,
            'reason': reason, 'detail': detail, 'rule_version': RULE_VERSION}


def _coverage_holds(materials, section, source_file):
    """coverage.json 的声明只适用于所列文件且哈希一致（输入说明第二节）。"""
    cov = materials.get('coverage', {}).get(section, {})
    if source_file not in cov.get('scope_files', []):
        return False
    declared = cov.get('file_sha256', {}).get(source_file)
    actual = materials.get('manifest', {}).get('sha256', {}).get(source_file)
    return bool(declared) and declared == actual


def _row_index(rows):
    """去掉表头后第 1 条记为 1。"""
    return {r['record_id']: n for n, r in enumerate(rows, 1)}


# ---------------------------------------------------------------- 身份依据

def identity_evidence(accounts, materials):
    ref = materials['reference_date']
    known = {a['source_id'] for a in accounts}
    evidence, findings = [], []
    linked = set()            # 有 same 依据的账户
    touched = set()           # 被任何有效依据提到的账户
    blocked_singleton = {}    # 不能作为“独立开户”采信的账户 -> 原因

    def accept(left, right, relation, record, source_file, source_row):
        evidence.append({'left': left, 'right': right, 'relation': relation,
                         'evidence_id': record['record_id'], 'source_file': source_file,
                         'source_row': source_row, 'rule_version': RULE_VERSION})
        touched.update([left, right])
        if relation == 'same':
            linked.update([left, right])

    # 1) 迁移记录：只有参考日有效的 success 可证明这两个账户是同一会员（身份说明第二节）。
    rows = materials.get(MIGRATION, [])
    valid, ignored = current_records(rows, ref, states=('success',))
    pos_of = _row_index(rows)
    for item in ignored:
        r = rows[item['source_row'] - 1]
        findings.append(_finding(r['record_id'], MIGRATION, item['source_row'],
                                 'MIGRATION_NOT_CURRENT_SUCCESS',
                                 f"状态 {r['status']}，{r['pos_source_id']}↔{r['crm_source_id']}；"
                                 '失败/撤销/状态不明只保留事件事实，不作合并依据，也不证明是两个人'))
    for n, r in valid:
        left, right = r['pos_source_id'], r['crm_source_id']
        if not verify_basis(r, materials):
            findings.append(_finding(r['record_id'], MIGRATION, n, 'BASIS_NOT_LOCATABLE',
                                     '依据文件/行/文档编号不能定位到这两个账户，不采信'))
            continue
        missing = [x for x in (left, right) if x not in known]
        if missing:
            findings.append(_finding(r['record_id'], MIGRATION, n, 'EXPORT_EXTERNAL_REFERENCE',
                                     f"引用的账户 {','.join(missing)} 不在本次导出中；保留引用，不补造账户或订单"))
            for x in (left, right):
                if x in known:
                    blocked_singleton[x] = 'EXPORT_EXTERNAL_REFERENCE'
            continue
        accept(left, right, 'same', r, MIGRATION, n)

    # 2) 账户核查记录：current 且依据可定位；same/different 照结论，其他结论保留未决。
    rows = materials.get(REVIEW, [])
    valid, ignored = current_records(rows, ref)
    for item in ignored:
        r = rows[item['source_row'] - 1]
        findings.append(_finding(r['record_id'], REVIEW, item['source_row'], item['reason'],
                                 '核查记录在参考日无效或已被明确替代，不作当前依据'))
    for n, r in valid:
        left, right = r['left_source_id'], r['right_source_id']
        if not verify_basis(r, materials):
            findings.append(_finding(r['record_id'], REVIEW, n, 'BASIS_NOT_LOCATABLE',
                                     '依据文件/行/文档编号不能定位到这两个账户，不采信'))
            continue
        missing = [x for x in (left, right) if x not in known]
        if missing:
            findings.append(_finding(r['record_id'], REVIEW, n, 'EXPORT_EXTERNAL_REFERENCE',
                                     f"结论 {r['conclusion']}；账户 {','.join(missing)} 不在本次导出中，"
                                     '保留历史引用和缺失范围，不补造账户或订单；在导出内一端不能凭“未列关联”视为独立开户'))
            for x in (left, right):
                if x in known:
                    blocked_singleton[x] = 'EXPORT_EXTERNAL_REFERENCE'
            continue
        relation = r['conclusion'] if r['conclusion'] in ('same', 'different') else 'unresolved'
        if relation == 'unresolved':
            findings.append(_finding(r['record_id'], REVIEW, n, 'REVIEW_CONCLUSION_UNRESOLVED',
                                     f"核查结论为 {r['conclusion']}，保留未决"))
        accept(left, right, relation, r, REVIEW, n)

    # 3) 有效依据直接矛盾：同一对账户既有 same 又有 different。框架会把整组标成 conflict，
    #    这里另记一条发现，便于向老周核查（身份说明第二节最后两段）。
    pairs = defaultdict(set)
    for e in evidence:
        pairs[frozenset((e['left'], e['right']))].add(e['relation'])
    for pair, rels in pairs.items():
        if {'same', 'different'} <= rels:
            a, b = sorted(pair)
            findings.append(_finding(None, REVIEW, None, 'VALID_EVIDENCE_CONFLICT',
                                     f'{a} 与 {b} 同时存在有效的同人与非同人依据，保留冲突，找老周核查'))

    # 4) 运营核验确认“异常注册”的账户 = 登记人未被确认，不按独立开户采信（coverage.json account_review.statement）。
    rows = materials.get(OPS, [])
    valid, _ = current_records(rows, ref)
    for n, r in valid:
        if r['kind'] == 'abnormal_identity' and r['conclusion'] == 'confirmed' and verify_basis(r, materials):
            sid = r['source_id']
            if sid in known:
                blocked_singleton.setdefault(sid, 'REGISTRANT_NOT_CONFIRMED')
                if sid in linked:
                    findings.append(_finding(r['record_id'], OPS, n, 'ABNORMAL_ACCOUNT_IN_IDENTITY_LINK',
                                             f'{sid} 确认异常注册，但有同人依据；身份按依据归组，运营排除仅作用于此账户，找老周核查'))

    # 5) 独立开户：没有同人关系、来源文件在开户核查覆盖内、未被上面任何一条阻断。
    singletons = []
    for a in accounts:
        sid = a['source_id']
        if sid in linked:
            continue
        if sid in blocked_singleton:
            findings.append(_finding(None, a['source_file'], a['source_row'], 'NOT_VERIFIED_SINGLETON:' + blocked_singleton[sid],
                                     f'{sid} 无可用同人关系，且不满足“独立开户”采信条件，保留未决财务桶'))
            continue
        if not _coverage_holds(materials, 'account_review', a['source_file']):
            findings.append(_finding(None, a['source_file'], a['source_row'], 'NOT_VERIFIED_SINGLETON:COVERAGE_NOT_DECLARED',
                                     f'{sid} 的来源文件不在开户核查覆盖声明内或哈希不符'))
            continue
        singletons.append(sid)

    return {'rule_version': RULE_VERSION, 'evidence': evidence,
            'verified_singletons': singletons, 'findings': findings}


# ---------------------------------------------------------------- 会员属性

def member_attributes(member_id, source_records):
    names, mobiles, tiers = {}, {}, {}
    sources, missing = [], []
    stores = []
    for s in sorted(source_records, key=lambda x: x['source_id']):
        raw, sid = s.get('raw', {}), s['source_id']
        crm = s['system'] == 'CRM'
        fields = [('name', 'nm' if crm else 'name'), ('masked_mobile', 'mobile')] + ([('tier', 'lv')] if crm else [])
        for field, col in fields:
            value = raw.get(col)
            entry = {'source_id': sid, 'source_file': s['source_file'], 'source_row': s['source_row'],
                     'field': field, 'source_field': col, 'raw_value': value}
            cleaned = _clean(value)
            if field == 'tier' and cleaned is not None:
                cleaned = TIER_MAP.get(cleaned)
                if cleaned is None:
                    entry['status'] = 'invalid'
                    missing.append({'field': field, 'source_id': sid, 'raw_value': value, 'reason': 'UNSUPPORTED_TIER'})
                    sources.append(entry)
                    continue
            if cleaned is None:
                entry['status'] = 'missing'
                missing.append({'field': field, 'source_id': sid, 'raw_value': value, 'reason': 'MISSING_MARKER'})
            else:
                entry['status'] = 'known'
                entry['value'] = cleaned
                {'name': names, 'masked_mobile': mobiles, 'tier': tiers}[field].setdefault(cleaned, []).append(sid)
            sources.append(entry)
        # 注册门店：只取来源账户自己的注册关系（框架已规范化）；POS 没有就保持未知，不用购买门店补。
        if s.get('registered_store'):
            stores.append(s['registered_store'])
            sources.append({'source_id': sid, 'source_file': s['source_file'], 'source_row': s['source_row'],
                            'field': 'registered_store', 'source_field': 'reg_shop', 'status': 'known',
                            'value': s['registered_store']})
        elif s['system'] == 'POS':
            missing.append({'field': 'registered_store', 'source_id': sid, 'raw_value': None,
                            'reason': 'POS_EXPORT_HAS_NO_REGISTRATION_STORE'})

    conflicts = []
    # D 组隔离副本：按身份说明第三节“姓名、手机号等属性出现差异时，保留来源和冲突”，把脱敏手机号差异也列为冲突。
    for field, values in (('name', names), ('tier', tiers), ('masked_mobile', mobiles)):
        if len(values) > 1:
            conflicts.append({'field': field, 'values': sorted(values),
                              'by_source': {v: sorted(ids) for v, ids in sorted(values.items())},
                              'selection': 'none_selected', 'basis': '无已核定的来源优先规则，保留冲突，不取第一条'})
    display_name = next(iter(names)) if len(names) == 1 else None
    tier = next(iter(tiers)) if len(tiers) == 1 else None
    return {
        'display_name': display_name,
        'names': sorted(names),
        'masked_mobiles': sorted(mobiles),
        'tier': tier,
        'conflicts': conflicts,
        'missing': missing,
        'source_ids': sorted(s['source_id'] for s in source_records),
        'registered_stores': sorted(set(stores)),
        'sources': sources,
        'attribute_rule_version': RULE_VERSION + '+d-mobile-conflict',
    }


# ---------------------------------------------------------------- 联系限制

def _split_tags(text):
    parts = [text or '']
    for d in TAG_DELIMITERS:
        parts = [p for chunk in parts for p in chunk.split(d)]
    return [p.strip() for p in parts if p.strip()]


def _contact_index(materials):
    """一次性建索引并缓存在 materials 中（prepare 对每个会员调用一次）。"""
    cached = materials.get('_w05_contact_index')
    if cached is not None:
        return cached
    ref = materials['reference_date']
    idx = {'restrictions': defaultdict(list), 'exclusions': defaultdict(list), 'pending': defaultdict(list)}

    # a) CRM 原备注（tag）中的明确限制文字。
    for n, r in enumerate(materials.get(CRM_MEMBERS, []), 1):
        for seg in _split_tags(r.get('tag')):
            for word, scope in TAG_SCOPES:
                if seg.startswith(word):
                    idx['restrictions']['CRM:' + r['hy_id']].append(
                        {'source_id': 'CRM:' + r['hy_id'], 'scope': scope, 'source_file': CRM_MEMBERS,
                         'source_row': n, 'quote': seg, 'rule_version': RULE_VERSION})
                    break

    # b) 勿扰工作账：原因本身不说明渠道；只有当前有效、依据可定位的补充确认才确定渠道，否则待核。
    confirms = materials.get(SCOPE_CONFIRM, [])
    conf_row = _row_index(confirms)
    valid, _ = current_records(confirms, ref)
    by_original = {}
    for n, c in valid:
        if c.get('original_file') == DND and verify_basis(c, materials):
            by_original[int(c['original_row'])] = (n, c)
    pending_by_original = {int(c['original_row']): (conf_row[c['record_id']], c)
                           for c in confirms if c.get('original_file') == DND and c['record_id'] not in
                           {x['record_id'] for _, x in valid}}
    for n, r in enumerate(materials.get(DND, []), 1):
        sid = 'CRM:' + (r.get('会员号') or '').strip()
        hit = by_original.get(n)
        if hit and hit[1]['source_id'] == sid and hit[1]['channel_scope'] in ('all', 'telephone', 'sms'):
            cn, c = hit
            quote = (f"勿扰名单原因“{r.get('原因')}”（登记 {r.get('登记日期')}）；补充确认 {c['record_id']}"
                     f"（{SCOPE_CONFIRM} 第 {cn} 行，依据 {c['basis_file']} 第 {c['basis_row']} 行：{c['summary']}）渠道={c['channel_scope']}")
            scope = c['channel_scope']
        else:
            p = pending_by_original.get(n)
            note = f"；补充确认 {p[1]['record_id']}（{SCOPE_CONFIRM} 第 {p[0]} 行）状态 {p[1]['status']}：{p[1]['summary']}" if p else '；无补充确认记录'
            quote = f"勿扰名单原因“{r.get('原因')}”（登记 {r.get('登记日期')}），渠道未明确{note}"
            scope = 'unknown'
        idx['restrictions'][sid].append({'source_id': sid, 'scope': scope, 'source_file': DND, 'source_row': n,
                                         'quote': quote, 'rule_version': RULE_VERSION})

    # c) 回访工作账中明确“要求不再联系”＝请勿再联系，限制所有渠道。
    for n, r in enumerate(materials.get(FOLLOWUP, []), 1):
        if (r.get('回访结果') or '').strip() == '要求不再联系':
            sid = 'CRM:' + r['会员号'].strip()
            idx['restrictions'][sid].append({'source_id': sid, 'scope': 'all', 'source_file': FOLLOWUP,
                                             'source_row': n, 'quote': f"回访结果“要求不再联系”（{r.get('回访日期')}）：{r.get('备注')}",
                                             'rule_version': RULE_VERSION})

    # d) 运营核验：当前有效、已确认、依据可定位才是排除；否则待核。
    rows = materials.get(OPS, [])
    valid, ignored = current_records(rows, ref)
    for n, r in valid:
        item = {'source_id': r['source_id'], 'kind': r['kind'], 'source_file': OPS, 'source_row': n,
                'quote': f"{r['record_id']}：{r['summary']}（依据 {r['basis_document_id']}）", 'rule_version': RULE_VERSION}
        if r['conclusion'] == 'confirmed' and verify_basis(r, materials):
            idx['exclusions'][r['source_id']].append({**item, 'verification': 'confirmed', 'record_scope': r['scope']})
        else:
            idx['pending'][r['source_id']].append({**item, 'verification': 'suspected' if r['conclusion'] == 'suspected' else 'unknown',
                                                   'record_scope': r['scope']})
    for item in ignored:
        r = rows[item['source_row'] - 1]
        if r.get('status') not in ('current',):
            idx['pending'][r['source_id']].append({'source_id': r['source_id'], 'kind': r['kind'], 'source_file': OPS,
                                                   'source_row': item['source_row'], 'verification': 'unknown',
                                                   'quote': f"{r['record_id']}：状态 {r.get('status')}，核验未完成", 'rule_version': RULE_VERSION,
                                                   'record_scope': r.get('scope')})
    materials['_w05_contact_index'] = idx
    return idx


def _schema_exclusion(x):
    """confirmed_exclusions / pending_verifications 只保留 Exclusion 契约字段。"""
    return {k: x[k] for k in ('source_id', 'kind', 'verification', 'source_file', 'source_row', 'quote', 'rule_version')}


def contact_constraints(member_id, source_records, materials, channel):
    idx = _contact_index(materials)
    sids = sorted(s['source_id'] for s in source_records)

    # 身份已核实的组件内，各来源限制合并生效；空白/较新记录不解除任何限制。
    evidence = [e for sid in sids for e in idx['restrictions'].get(sid, [])]
    scopes = {e['scope'] for e in evidence}
    channels = {}
    for c in ('telephone', 'sms'):
        if 'all' in scopes or c in scopes:
            channels[c] = 'blocked'          # 明确禁止优先，不降为待核
        elif 'unknown' in scopes:
            channels[c] = 'unknown'          # 渠道范围待核，不是许可
        else:
            channels[c] = 'no_known_restriction'

    confirmed, account_exclusions, member_excluded = [], [], False
    for sid in sids:
        for x in idx['exclusions'].get(sid, []):
            confirmed.append(_schema_exclusion(x))
            if x['record_scope'] == 'member':
                member_excluded = True       # 员工结论经已核实身份作用于整个会员
            else:
                account_exclusions.append(sid)  # 异常注册只作用于记录指定的账户
    account_exclusions = sorted(set(account_exclusions))
    pending = [_schema_exclusion(x) for sid in sids for x in idx['pending'].get(sid, [])]
    coverage_complete = bool(sids) and all(_coverage_holds(materials, 'operational_verification', s['source_file'])
                                           for s in source_records)
    status = 'unknown' if pending or 'unknown' in channels.values() or not coverage_complete else 'ok'
    return {
        'member_id': member_id,
        'status': status,
        'channels': channels,
        'restriction_evidence': evidence,
        'member_excluded': member_excluded,
        'account_exclusions': account_exclusions,
        'all_source_accounts_excluded': bool(sids) and set(account_exclusions) == set(sids),
        'confirmed_exclusions': confirmed,
        'pending_verifications': pending,
        'verification_coverage_complete': coverage_complete,
        'actual_contact_authorized': False,
        'requested_channel': channel,
        'policy_rule_version': RULE_VERSION,
    }
