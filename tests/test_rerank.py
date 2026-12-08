from jobradar import rerank
from jobradar.match import Match, Profile


def M(i, score=0):
    return Match(i, f"job{i}", "Acme", "Berlin", "DE", "u", "", {"role_family": "education"},
                 score, [])


def test_rerank_orders_by_llm():
    seen = {}

    def fake(key, messages):
        seen["text"] = messages[1]["content"]
        return {"scores": [{"id": 1, "score": 2}, {"id": 2, "score": 9}, {"id": 3, "score": 9}]}

    p = Profile(role_families=("education",))
    out = rerank.rerank(p, [M(1, 50), M(2, 0), M(3, 10)], {1: "teach kids"}, "k", asker=fake)
    assert [m.posting_id for m in out] == [3, 2, 1]          # 9 (hand 10) > 9 (hand 0) > 2
    assert out[0].reasons == ["llm:9"]
    assert "teach kids" in seen["text"]


def test_rerank_falls_back_on_failure():
    ms = [M(1, 50), M(2, 0)]

    def broken(key, messages):
        raise TimeoutError

    assert rerank.rerank(Profile(), ms, {}, "k", asker=broken) == ms
    assert rerank.rerank(Profile(), ms, {}, "k", asker=lambda k, m: {"scores": []}) == ms


def test_rerank_keeps_why_note():
    seen = {}

    def fake(key, messages):
        seen["system"] = messages[0]["content"]
        return {"scores": [{"id": 1, "score": 3, "why": "Different field."},
                           {"id": 2, "score": 8, "why": "  Your  field. "}]}

    out = rerank.rerank(Profile(), [M(1), M(2)], {}, "k", asker=fake)
    assert out[0].reasons == ["llm:8", "note:Your field."]
    assert "in English" in seen["system"]


def test_one_posting_per_company_after_rerank():
    from jobradar.match import cap_per_company
    ms = [Match(i, f"job{i}", co, "London", "GB", "u", "", {}, 0, [])
          for i, co in [(1, "Lendable"), (2, "Lendable Ltd."), (3, "lendable"), (4, "Acme")]]
    assert [m.posting_id for m in cap_per_company(ms, 1)] == [1, 2, 4]   # "Ltd." differs
    assert [m.posting_id for m in cap_per_company(ms, 2)] == [1, 2, 3, 4]
    assert cap_per_company(ms, None) == ms


def test_prompt_asks_for_1_to_100():
    assert "from 1 to 100" in rerank.system_prompt(Profile())
    assert '"score": <1-100>' in rerank.system_prompt(Profile())
