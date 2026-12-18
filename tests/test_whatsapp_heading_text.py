from __future__ import annotations


def test_heading():
    from kazma_gateway.adapters.whatsapp_format import md_to_whatsapp

    assert md_to_whatsapp("# Title ###") == "*Title*"
    assert md_to_whatsapp("# تعلم C#") == "*تعلم C#*"

    assert md_to_whatsapp("## Learn C#") == "*Learn C#*"
