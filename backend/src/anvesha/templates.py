"""Research templates: what kind of research a project is, and how its report is shaped.

A template adds guidance to the lead researcher's plan and to each researcher, and sets
the report's structure. The evidence rules never change: every claim still needs a
verbatim quote from a saved source, whatever the template.

Templates live in code, not the database. A project stores the template's id, and each
run copies it when it starts (like the question and depth), so retrying or resuming a
run always uses the template it began with.
"""

from dataclasses import dataclass
from typing import Literal, get_args

TemplateId = Literal["general", "literature_review", "market_scan", "fact_check"]
TEMPLATE_IDS: tuple[str, ...] = get_args(TemplateId)
DEFAULT_TEMPLATE: TemplateId = "general"


@dataclass(frozen=True)
class ResearchTemplate:
    id: TemplateId
    name: str
    description: str
    # Shown as a placeholder in the new-research form.
    example: str
    # Appended to the lead researcher's planning prompt ("" adds nothing).
    plan: str
    # Appended to every researcher's prompt.
    research: str
    # The writer's "Format" section: the report's structure.
    report: str


GENERAL_REPORT = """- Start with a `# ` title.
- `## Summary`: 3 to 6 sentences answering the research question directly.
- `## Findings`: organised into `### ` subsections by theme, not by source.
- `## Contradictions and uncertainties`: only if findings disagree or evidence is weak.
- `## Open questions`: what the evidence couldn't answer."""

TEMPLATES: dict[str, ResearchTemplate] = {
    template.id: template
    for template in (
        ResearchTemplate(
            id="general",
            name="General research",
            description="Answer any question with a cited report organised by theme.",
            example="How do heat pumps perform in cold climates?",
            plan="",
            research="",
            report=GENERAL_REPORT,
        ),
        ResearchTemplate(
            id="literature_review",
            name="Literature review",
            description=(
                "Survey the published research on a topic: main themes, methods, debates and gaps."
            ),
            example="What does the research say about spaced repetition for adult learners?",
            plan=(
                "This is a literature review. Plan sub-questions that map the body of "
                "research rather than a single answer: key definitions and scope, the main "
                "strands of findings, the methods and study designs used, points of "
                "disagreement between studies, and gaps the literature itself identifies. "
                "Prefer peer-reviewed papers, systematic reviews and meta-analyses found "
                "with scholarly search over news and blogs."
            ),
            research=(
                "This is a literature review. Prefer peer-reviewed studies, systematic "
                "reviews and meta-analyses (use `scholar_search`, then read the paper or "
                "its open-access PDF). In statements, say what kind of study it is and, "
                "where the quote gives them, its sample, setting and year. Record results "
                "that conflict with other studies as well as ones that agree."
            ),
            report="""- Start with a `# ` title.
- `## Summary`: 3 to 6 sentences on what the research as a whole shows.
- `## Scope and key concepts`: the definitions and boundaries the literature uses.
- `## Themes in the literature`: organised into `### ` subsections by theme. Say how strong and consistent the evidence for each theme is.
- `## Methods and quality of evidence`: the kinds of studies behind the findings and their limits.
- `## Debates and conflicting results`: only if studies disagree.
- `## Research gaps`: what the literature hasn't settled, including gaps the sources point out.""",
        ),
        ResearchTemplate(
            id="market_scan",
            name="Market scan",
            description=(
                "Size up a market: its size and growth, key players, customers, business "
                "models, trends and risks."
            ),
            example="What does the market for home battery storage in Europe look like?",
            plan=(
                "This is a market scan. Plan sub-questions that cover: market size and "
                "growth (with dates and who estimates them), the main companies and how "
                "they compete, customer segments and demand drivers, business models and "
                "pricing, recent trends and technology shifts, and regulation and risks. "
                "Prefer primary and recent sources: company filings and reports, official "
                "statistics, regulators and reputable industry analysts."
            ),
            research=(
                "This is a market scan. Prefer recent primary sources (company filings and "
                "investor reports, official statistics, regulators) over press releases "
                "and marketing pages. Every figure needs its date and who produced it, so "
                "put both in the statement. A company's claims about itself are claims: "
                "attribute them. Market-size estimates vary widely between analysts, so "
                "record more than one where you find them."
            ),
            report="""- Start with a `# ` title.
- `## Summary`: 3 to 6 sentences on the market's size, direction and the main things to know.
- `## Market size and growth`: figures with their dates and sources; if estimates differ, show the range.
- `## Key players`: the main companies and how they compete. A Markdown table is fine, with citations in its cells.
- `## Customers and demand`: segments and what drives demand.
- `## Business models and pricing`.
- `## Trends`: recent and emerging shifts.
- `## Risks and regulation`.
- `## Open questions`: what the evidence couldn't establish.""",
        ),
        ResearchTemplate(
            id="fact_check",
            name="Fact check",
            description=(
                "Check a claim against the evidence and give a verdict, with the evidence "
                "for and against."
            ),
            example='Is it true that "we only use 10% of our brains"?',
            plan=(
                "This is a fact check of the claim in the research question. Plan "
                "sub-questions that: break the claim into its separately checkable parts; "
                "trace where the claim comes from (its original source or data); look for "
                "the strongest evidence supporting it; and look for the strongest evidence "
                "against it. Prefer primary sources and original data over articles that "
                "repeat the claim."
            ),
            research=(
                "This is a fact check. Look for the original source of the claim and for "
                "primary evidence (official data, the original study, the full statement in "
                "context). Record evidence against the claim as carefully as evidence for "
                "it. Articles that only repeat the claim are not evidence that it is true."
            ),
            report="""- Start with a `# ` title naming the claim.
- `## Verdict`: begin with exactly one of **Supported**, **Partly supported**, **Not supported**, **Contradicted by the evidence** or **Unproven (not enough evidence)**, then 2 to 4 sentences explaining why. The verdict must follow from the cited findings; if the evidence is thin, the verdict is Unproven.
- `## The claim`: what exactly was checked, split into parts if it makes several claims.
- `## Evidence for`.
- `## Evidence against`.
- `## Context`: where the claim comes from and what it leaves out, if the evidence shows this.
- `## What remains unverified`.""",
        ),
    )
}


def get_template(template_id: str | None) -> ResearchTemplate:
    """The template with this id. Unknown ids (e.g. a template removed in a later version)
    fall back to general research rather than failing a run."""
    return TEMPLATES.get(template_id or DEFAULT_TEMPLATE) or TEMPLATES[DEFAULT_TEMPLATE]
