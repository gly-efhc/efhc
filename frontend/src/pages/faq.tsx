import React, { useMemo } from "react";
import { LayoutContext } from "../components/Layout";
import { Card } from "../components/ui/Card";
import { FaqSearchBar } from "../components/faq/FaqSearchBar";
import { FaqNoResultsState } from "../components/faq/FaqNoResultsState";
import { FaqVerticalTree } from "../components/faq/FaqVerticalTree";
import { FaqKeywordTags } from "../components/faq/FaqKeywordTags";
import { useT } from "../hooks/useT";
import { useFaqCatalog } from "../hooks/faq/useFaqCatalog";
import { useFaqNavigation } from "../hooks/faq/useFaqNavigation";
import { useFaqSearch } from "../hooks/faq/useFaqSearch";
import { FaqAnswerText } from "../components/faq/FaqAnswerText";
import type { FaqSection } from "../data/faq/types";
import { useInterfaceVariantSurface } from "../hooks/useInterfaceVariantSurface";
import { TutorialLaunchButton } from "../features/tutorial/TutorialHost";

function normalizedFaqTitle(value: string): string {
  return value.trim().toLocaleLowerCase().replace(/\s+/g, " ");
}

function isRedundantSingleSubsection(section: FaqSection): boolean {
  return section.subsections.length === 1
    && normalizedFaqTitle(section.subsections[0]?.title || "")
      === normalizedFaqTitle(section.title);
}

// Independent FAQ page templates; do not change the protected Profile preview.
function FaqPageIndex(props: {
  entries: { id: string; title: string; count: number }[];
  questionsLabel: string;
  level: "sections" | "subsections";
  onOpen: (id: string) => void;
  leadingAction?: React.ReactNode;
}) {
  return (
    <div className="efhc-faq-page-index" data-faq-index-level={props.level}>
      {props.leadingAction}
      {props.entries.map(entry => (
        <button type="button" key={entry.id} className="efhc-faq-page-index-row"
          onClick={() => props.onOpen(entry.id)}>
          <strong>{entry.title}</strong>
          <span className="efhc-faq-page-index-count" aria-label={`${entry.count} ${props.questionsLabel}`}>{entry.count}</span>
        </button>
      ))}
    </div>
  );
}

// Route-owned disclosure: consistent question/answer geometry in drilldown and search.
function FaqPageQuestion(props: {
  item: FaqSection["subsections"][number]["items"][number];
  isOpen: boolean;
  onToggle: () => void;
  context?: string;
}) {
  return (
    <details className="efhc-faq-question-node" open={props.isOpen}>
      <summary onClick={event => { event.preventDefault(); props.onToggle(); }}>
        <span>{props.item.question}</span>
      </summary>
      <div className="efhc-faq-answer-block">
        {props.context ? <div className="efhc-faq-result-context">{props.context}</div> : null}
        <FaqAnswerText text={props.item.answer} />
        {props.item.keywords?.length ? <FaqKeywordTags tags={props.item.keywords} /> : null}
      </div>
    </details>
  );
}

function FaqPageContext(props: {
  title: string; backLabel: string; onBack: () => void;
}) {
  return (
    <div className="efhc-faq-page-context">
      <button type="button" className="efhc-faq-page-back" onClick={props.onBack}>
        <span aria-hidden="true">←</span> {props.backLabel}
      </button>
      <h2>{props.title}</h2>
    </div>
  );
}

export default function FaqPage() {
  const t = useT();
  const ctx = React.useContext(LayoutContext);
  const faq = useFaqCatalog(ctx.lang);
  const catalog = faq.catalog;
  const nav = useFaqNavigation();
  const search = useFaqSearch(catalog);
  const faqSurface = useInterfaceVariantSurface<HTMLDivElement>("FQ", {
    dotsPlacement: "below",
  });
  const variant = faqSurface.variant;

  const selectedSection = useMemo(
    () => catalog.sections.find((section) => section.id === nav.sectionId) || null,
    [catalog.sections, nav.sectionId],
  );
  const selectedSubsection = useMemo(
    () => selectedSection?.subsections.find(
      (subsection) => subsection.id === nav.subsectionId,
    ) || null,
    [nav.subsectionId, selectedSection],
  );
  const renderIndex = () => (
    <FaqPageIndex entries={catalog.sections.map(section => ({
      id: section.id, title: section.title,
      count: section.subsections.reduce((sum, sub) => sum + sub.items.length, 0),
    }))} level="sections" questionsLabel={t("faq.questions_count")} onOpen={nav.openSection}
      leadingAction={<TutorialLaunchButton lang={ctx.lang} appearance="index" />} />
  );
  const renderQuestions = (section: FaqSection, subsection: FaqSection["subsections"][number]) => (
    <div className="efhc-faq-page-question-list">
      {subsection.items.map(item => (
        <FaqPageQuestion key={item.id} item={item} isOpen={nav.openItemIds.has(item.id)}
          onToggle={() => nav.openQuestion(section.id, subsection.id, item.id)} />
      ))}
    </div>
  );
  const renderDrilldown = () => {
    if (!selectedSection) return renderIndex();
    const redundant = isRedundantSingleSubsection(selectedSection);
    const subsection = redundant ? selectedSection.subsections[0] : selectedSubsection;
    return (
      <>
        <FaqPageContext title={subsection && !redundant ? subsection.title : selectedSection.title}
          backLabel={t(subsection && !redundant ? "faq.back_to_subsections" : "faq.back_to_sections")}
          onBack={subsection && !redundant ? nav.goToSubsections : nav.goToSections} />
        {subsection ? renderQuestions(selectedSection, subsection) : (
          <FaqPageIndex entries={selectedSection.subsections.map(sub => ({
            id: sub.id, title: sub.title, count: sub.items.length,
          }))} level="subsections" questionsLabel={t("faq.questions_count")}
            onOpen={subId => nav.openSubsection(selectedSection.id, subId)} />
        )}
      </>
    );
  };
  const renderTopicFocus = () => {
    if (!selectedSection) return renderIndex();
    return (
      <div className="efhc-faq-page-focused">
        <FaqPageContext title={selectedSection.title}
          backLabel={t("faq.back_to_sections")} onBack={nav.goToSections} />
        {isRedundantSingleSubsection(selectedSection)
          ? renderQuestions(selectedSection, selectedSection.subsections[0])
          : <FaqVerticalTree catalog={{ ...catalog, sections: [selectedSection] }}
              openItemIds={nav.openItemIds} onToggleQuestion={nav.toggleQuestion}
              compactTreeProof="v103-topic-focus" showSectionMetadata={false} />}
      </div>
    );
  };
  const renderVariantBody = () => {
    if (variant === "FQ-03" || variant === "FQ-07") return renderDrilldown();
    if (variant === "FQ-04") return renderTopicFocus();
    return (
      <FaqVerticalTree catalog={catalog} defaultSectionId={nav.sectionId} openItemIds={nav.openItemIds}
        onToggleQuestion={nav.toggleQuestion}
        compactTreeProof={`v103-${variant.toLowerCase()}`} showSectionMetadata={false}
        leadingAction={<TutorialLaunchButton lang={ctx.lang} appearance="tree" />} />
    );
  };

  return (
    <div
      key={faq.catalogLang}
      ref={faqSurface.ref}
      {...faqSurface.handlers}
      className="efhc-faq-shell grid gap-3"
      data-fq={variant}
      data-fq-family="global-theme"
      data-fq-ux={
        variant === "FQ-01" ? "compact-tree"
          : variant === "FQ-02" ? "collapsed-outline"
            : variant === "FQ-03" ? "drilldown"
              : variant === "FQ-04" ? "topic-focus"
                : variant === "FQ-05" ? "collapsed-handbook"
                  : variant === "FQ-06" || variant === "FQ-13" ? "minimal-accordion"
                    : "quick-sections"
      }
      data-public-visual-trust="profile-wallet-history-faq"
      data-public-surface="faq"
      data-faq-compact-tree="1309"
      data-faq-no-horizontal-pills="true"
      data-public-no-admin-diagnostics="true"
      data-public-no-raw-payload="true"
    >
      <Card className="efhc-faq-page-head">
      <header className="efhc-faq-user-header" data-faq-user-header="simple">
        <h1>{t("faq.title")}</h1>
      </header>

      <div className="efhc-faq-search-zone">
        <FaqSearchBar
          value={search.query}
          onChange={search.setQuery}
          placeholder={t("faq.search_placeholder")}
          inputLabel={t("faq.search_placeholder")}
          clearLabel={t("faq.reset_search")}
          resultCount={search.hasQuery ? search.results.length : undefined}
          resultCountLabel={search.hasQuery
            ? `${t("faq.search_results")}: ${search.results.length}`
            : undefined}
          onClear={search.clearQuery}
        />
      </div>
      </Card>

      {search.hasQuery ? (
        <section className="efhc-faq-page-body" aria-label={t("faq.search_results")}>
          <h2 className="efhc-faq-results-heading">{t("faq.search_results")}</h2>
          {search.results.length ? (
            <div className="efhc-faq-search-results">
              {search.results.map((hit) => (
                <FaqPageQuestion key={hit.item.id} item={hit.item}
                  isOpen={nav.openItemIds.has(hit.item.id)}
                  onToggle={() => nav.toggleQuestion(hit.item.id)}
                  context={normalizedFaqTitle(hit.section.title) === normalizedFaqTitle(hit.subsection.title)
                    ? hit.section.title
                    : `${hit.section.title} → ${hit.subsection.title}`} />
              ))}
            </div>
          ) : (
            <FaqNoResultsState
              title={t("faq.no_matches")}
              detail={t("faq.search_scope")}
              onReset={search.clearQuery}
            />
          )}
        </section>
      ) : (
        <div className="efhc-faq-page-body">{renderVariantBody()}</div>
      )}
    </div>
  );
}
