from deadlock_helper.tooltips import item_tooltip, plain


def test_plain_strips_svg_tags_and_tokens():
    s = 'Gain a <span class="highlight">Barrier</span> when hit by <svg width="1"><path d="M0"/></svg>\n<span>spirit</span> damage {g:citadel_binding:x}'
    assert plain(s) == "Gain a Barrier when hit by\nspirit damage"


def test_item_tooltip_sections_and_stats():
    item = {
        "activation": "passive",
        "properties": {
            "TechResist": {"label": "Spirit Resist", "value": "15", "prefix": "{s:sign}", "postfix": "%"},
            "CombatBarrier": {"label": "Barrier", "value": "300"},
            "AbilityCastRange": {"label": "Cast Range", "value": "0", "postfix": "m"},
            "Regen": {"label": "Out of Combat Regen", "value": "2.5", "prefix": "{s:sign}"},
        },
        "tooltip_sections": [
            {"section_type": "innate", "section_attributes": [{"properties": ["Regen"], "elevated_properties": []}]},
            {"section_type": "passive", "section_attributes": [
                {"loc_string": "Gain a <b>Barrier</b>.", "properties": ["AbilityCastRange"], "important_properties": ["CombatBarrier", "TechResist"]}]},
        ],
    }
    tip = item_tooltip(item)
    assert [s["type"] for s in tip["sections"]] == ["innate", "passive"]
    assert tip["sections"][0]["stats"] == [["+2.5", "Out of Combat Regen"]]
    passive = tip["sections"][1]
    assert passive["text"] == "Gain a Barrier."
    assert passive["important"] == [["300", "Barrier"], ["+15%", "Spirit Resist"]]
    assert passive["stats"] == []  # zero-valued cast range is hidden
