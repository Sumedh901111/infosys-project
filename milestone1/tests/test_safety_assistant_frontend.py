from pathlib import Path


FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
APP_JS = (FRONTEND / "app.js").read_text(encoding="utf-8")
PAGE = (FRONTEND / "safety-assistant.html").read_text(encoding="utf-8")


def test_markdown_renderer_builds_safe_formatted_dom_and_unescapes_pipes():
    start = APP_JS.index("function appendAssistantInlineMarkdown")
    end = APP_JS.index("function renderAssistantSources", start)
    renderer = APP_JS[start:end]
    assert "parent.append(document.createTextNode" in renderer
    assert "document.createElement(\"strong\")" in renderer
    assert "document.createElement(\"em\")" in renderer
    assert "document.createElement(\"table\")" in renderer
    assert 'document.createElement(ordered ? "ol" : "ul")' in renderer
    assert "document.createElement(\"p\")" in renderer
    assert 'char === "|" ? "|"' in renderer
    assert "innerHTML" not in renderer
    assert "node.href = parsed[2]" in renderer
    assert "https?:\\/\\/" in renderer


def test_dynamic_source_sections_are_grouped_and_citation_linked():
    assert "JSON.stringify([source.filename ?? null, source.page ?? null])" in APP_JS
    assert 'passage.id = `source-${source.citation}`' in APP_JS
    assert 'node.href = `#source-${token.slice(1, -1)}`' in APP_JS
    assert 'source.text || "Passage text was not returned."' in APP_JS


def test_answer_and_passage_contrast_styles_are_explicit_and_responsive():
    assert ".assistant-answer-markdown{color:#1e293b" in PAGE
    assert ".assistant-passage-text{margin:0;color:#1e293b" in PAGE
    assert ".assistant-section>h2{margin:0 0 14px;color:#18395f" in PAGE
    assert ".assistant-zone-label" in PAGE and "color:#334155" in PAGE
    assert "@media(max-width:650px)" in PAGE


def test_unified_assistant_includes_image_preview_clear_and_ordered_results():
    assert 'id="assistantImagePreview"' in PAGE
    assert 'id="assistantImageClear"' in PAGE
    assert 'id="assistantClear"' in PAGE
    assert 'accept="image/jpeg,image/png,image/webp' in PAGE
    assert '"Direct Answer"' in APP_JS
    assert '"Annotated Workplace Image"' in APP_JS
    assert '"PPE Detection Summary"' in APP_JS
    assert '"Person-Wise PPE Assessment"' in APP_JS
    assert '"Policy Analysis"' in APP_JS
    assert '"Corrective Actions"' in APP_JS
    assert "loadAuthenticatedMedia(annotated, result.annotated_image_url)" in APP_JS
    assert '"LangGraph Execution Steps"' in APP_JS
    result_renderer = APP_JS[APP_JS.index("async function initSafetyAssistantPage") : APP_JS.index("async function startApplication")]
    order = [
        result_renderer.index('addBlock(output, "Direct Answer"'),
        result_renderer.index('"Annotated Workplace Image"'),
        result_renderer.index('"People Count Summary"'),
        result_renderer.index('"PPE Detection Summary"'),
        result_renderer.index('"Person-Wise PPE Assessment"'),
        result_renderer.index('"Policy Analysis"'),
        result_renderer.index('"Policy Applicability"'),
        result_renderer.index('"Corrective Actions"'),
        result_renderer.index("renderAssistantSources(output"),
        result_renderer.index('"LangGraph Execution Steps"'),
    ]
    assert order == sorted(order)

