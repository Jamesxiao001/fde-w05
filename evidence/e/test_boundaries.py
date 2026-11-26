# 小样本，人工构造，不是青禾记录。只测客户函数的业务判断，不改青禾订单。
# 运行（工程根目录）：.venv\Scripts\python.exe work\tests\test_boundaries.py
import sys, hashlib
sys.path[:0] = ["platform", "customer/w05"]
import solution

REF = "2026-09-01"
FAKE_SHA = {"crm_member_export.csv": "h1", "pos_member_export.csv": "h2"}
COVERAGE = {
    "account_review": {"scope_files": list(FAKE_SHA), "file_sha256": FAKE_SHA},
    "operational_verification": {"scope_files": list(FAKE_SHA), "file_sha256": FAKE_SHA},
}


def acct(sid, row, name, mobile, store=None, lv="普通", tag="-"):
    crm = sid.startswith("CRM:")
    raw = ({"hy_id": sid[4:], "nm": name, "mobile": mobile, "lv": lv, "tag": tag, "reg_shop": store or ""}
           if crm else {"pos_member_id": sid[4:], "name": name, "mobile": mobile})
    return {"source_id": sid, "system": sid[:3], "source_file": "crm_member_export.csv" if crm else "pos_member_export.csv",
            "source_row": row, "registered_store": store if crm else None, "raw": raw}


def basis(doc, accounts):
    return {"document_id": doc, "kind": "X", "source_accounts": "|".join(accounts), "checked_at": REF,
            "checked_material": "样本", "issuer": "样本"}


def review(rid, left, right, conclusion, basis_row, doc):
    return {"record_id": rid, "left_source_id": left, "right_source_id": right, "conclusion": conclusion,
            "status": "current", "confirmed_at": "2026-08-31", "valid_from": "2026-08-31", "valid_until": "2026-09-02",
            "basis_file": "business_basis.csv", "basis_row": str(basis_row), "basis_document_id": doc,
            "scope": "specified_accounts", "summary": "样本", "replaces_record_id": ""}


def materials(**files):
    m = {"reference_date": REF, "coverage": COVERAGE, "manifest": {"sha256": FAKE_SHA}}
    for name in ["business_basis.csv", "migration_records.csv", "account_review_records.csv",
                 "operational_verification.csv", "contact_scope_confirmation.csv", "小林工作账_勿扰名单.csv",
                 "小林工作账_回访名单.csv", "crm_member_export.csv"]:
        m[name] = []
    m.update(files)
    return m


# 1. 弱线索：两个账户同名同脱敏手机，没有任何迁移/核查记录 → 不合并；两者都按“未列关联＝独立开户”处理。
a = [acct("CRM:S1", 1, "张三", "138****0001"), acct("POS:P1", 1, "张三", "138****0001")]
r = solution.identity_evidence(a, materials())
assert r["evidence"] == [], "弱线索不能产生同人依据"
assert sorted(r["verified_singletons"]) == ["CRM:S1", "POS:P1"]
print("1 弱线索不合并：通过")

# 2. 有效依据冲突：同一对账户既有 same 又有 different → 两条都交给框架（框架判 conflict），并记 VALID_EVIDENCE_CONFLICT。
a = [acct("CRM:S1", 1, "张三", "138****0001"), acct("CRM:S2", 2, "张三", "138****0001")]
bb = [basis("D1", ["CRM:S1", "CRM:S2"]), basis("D2", ["CRM:S1", "CRM:S2"])]
rv = [review("R1", "CRM:S1", "CRM:S2", "same", 1, "D1"), review("R2", "CRM:S1", "CRM:S2", "different", 2, "D2")]
r = solution.identity_evidence(a, materials(**{"business_basis.csv": bb, "account_review_records.csv": rv}))
assert sorted(e["relation"] for e in r["evidence"]) == ["different", "same"]
assert any(f["reason"] == "VALID_EVIDENCE_CONFLICT" for f in r["findings"])
assert r["verified_singletons"] == [], "冲突组不能当独立开户"
print("2 有效依据冲突保留：通过")

# 3. 依据不能定位（basis_document_id 不含这两个账户）→ 不采信，记 BASIS_NOT_LOCATABLE。
rv = [review("R3", "CRM:S1", "CRM:S2", "same", 1, "D_OTHER")]
r = solution.identity_evidence(a, materials(**{"business_basis.csv": [basis("D_OTHER", ["CRM:S9"])], "account_review_records.csv": rv}))
assert r["evidence"] == [] and any(f["reason"] == "BASIS_NOT_LOCATABLE" for f in r["findings"])
print("3 依据不能定位不采信：通过")

# 4. 属性：姓名冲突 vs 真实缺失 vs 正常值分别表达；POS 无注册门店保持未知。
recs = [acct("CRM:S1", 1, "林欣", "138****0001", store="1203", lv="金卡"),
        acct("CRM:S2", 2, "无", "138****0001", store="1004", lv="2"),
        acct("POS:P1", 1, "林新", "139****0002")]
at = solution.member_attributes("U1", recs)
assert at["display_name"] is None and at["names"] == ["林新", "林欣"]
assert {c["field"] for c in at["conflicts"]} == {"name", "tier"}, "姓名、等级来源不一致是冲突"
assert any(m["field"] == "name" and m["raw_value"] == "无" for m in at["missing"]), "“无”是缺失标记，不是姓名"
assert at["registered_stores"] == ["1004", "1203"], "多门店去重保留，POS 不补门店"
at2 = solution.member_attributes("U2", [acct("CRM:S3", 3, "王五", "137****0003", store="1203")])
assert at2["display_name"] == "王五" and at2["conflicts"] == [] and at2["tier"] == "普通"
print("4 冲突/缺失/正常值分别表达：通过")

# 5. 限制：明确禁止 + 待核同时存在 → 禁止渠道保持 blocked，另一渠道 unknown；空白不解除。
dnd = [{"会员号": "S1", "原因": "本人要求", "登记日期": "2025-01-01"}]
crm_rows = [{"hy_id": "S1", "tag": "勿打电话-本人要求"}, {"hy_id": "S2", "tag": "-"}]
m = materials(**{"小林工作账_勿扰名单.csv": dnd, "crm_member_export.csv": crm_rows})
p = solution.contact_constraints("U1", [acct("CRM:S1", 1, "a", "b", store="1203"), acct("CRM:S2", 2, "a", "b", store="1203")], m, None)
assert p["channels"] == {"telephone": "blocked", "sms": "unknown"}, p["channels"]
assert p["status"] == "unknown" and p["actual_contact_authorized"] is False
print("5 禁止不降级、待核不当许可：通过")

# 6. 运营核验：异常只作用于指定账户；员工作用于会员。
ops = [{"record_id": "OP1", "source_id": "CRM:S1", "kind": "abnormal_identity", "conclusion": "confirmed", "status": "current",
        "scope": "account", "confirmed_at": REF, "valid_from": "2026-08-31", "valid_until": "2026-09-02",
        "basis_file": "business_basis.csv", "basis_row": "1", "basis_document_id": "DOP", "summary": "样本"}]
m = materials(**{"operational_verification.csv": ops, "business_basis.csv": [basis("DOP", ["CRM:S1"])]})
p = solution.contact_constraints("U1", [acct("CRM:S1", 1, "a", "b", store="1"), acct("CRM:S2", 2, "a", "b", store="1")], m, None)
assert p["account_exclusions"] == ["CRM:S1"] and not p["all_source_accounts_excluded"] and not p["member_excluded"]
print("6 账户排除不扩大为会员排除：通过")
print("全部通过")
