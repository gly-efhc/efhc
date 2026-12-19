import React from "react";

type Props = {
  text: string;
  compact?: boolean;
};

function inlineMarkup(text: string): React.ReactNode[] {
  const parts = text.split(/(\[[^\]\r\n]+\]\(https:\/\/[a-zA-Z0-9.-]+\/[\w/-]+\)|\*\*[^*]+\*\*|https:\/\/[a-zA-Z0-9.-]+\/[\w/-]+)/g).filter(Boolean);
  return parts.map((part, index) => {
    const namedLink = part.match(/^\[([^\]\r\n]+)\]\((https:\/\/[a-zA-Z0-9.-]+\/[\w/-]+)\)$/);
    if (namedLink) {
      const isDyor = namedLink[1] === "DYOR" && namedLink[2].startsWith("https://dyor.io/");
      return <a key={index} className={isDyor ? "efhc-faq-dyor-link" : undefined} href={namedLink[2]} target="_blank" rel="noopener noreferrer">{namedLink[1]}</a>;
    }
    if (part.startsWith("https://")) {
      return <a key={index} href={part} target="_blank" rel="noopener noreferrer">{part}</a>;
    }
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={`${index}-${part}`}>{part.slice(2, -2)}</strong>;
    }
    return <React.Fragment key={`${index}-${part}`}>{part}</React.Fragment>;
  });
}

function normalizeLine(line: string): string {
  return line.replace(/\s+$/g, "");
}

function tableCells(line: string): string[] | null {
  const trimmed = line.trim();
  if (!trimmed.startsWith("|") || !trimmed.endsWith("|")) return null;
  return trimmed.slice(1, -1).split("|").map(cell => cell.trim());
}

function readAnswerTable(lines: string[]) {
  if (lines.length < 3) return null;
  const [headers, separator, ...rows] = lines.map(tableCells);
  if (!headers || headers.length !== 3 || headers.some(cell => !cell) ||
      !separator || separator.length !== headers.length ||
      !separator.every(cell => /^:?-{3,}:?$/.test(cell))) return null;
  const body = rows.filter((row): row is string[] => row !== null && row.length === headers.length);
  return body.length === rows.length ? { headers, body } : null;
}

export function FaqAnswerText(props: Props) {
  const blocks = props.text
    .replace(/\r\n?/g, "\n")
    .split(/\n{2,}/)
    .map((block) => block.trim())
    .filter(Boolean);

  return (
    <div
      className={
        props.compact
          ? "efhc-faq-answer-content is-compact"
          : "efhc-faq-answer-content"
      }
    >
      {blocks.map((block, blockIndex) => {
        const lines = block.split("\n").map(normalizeLine).filter(Boolean);
        const table = readAnswerTable(lines);
        if (table) {
          return (
            <div className="efhc-faq-table-scroll" tabIndex={0} key={`table-${blockIndex}`}>
              <table className="efhc-faq-level-table">
                <thead><tr>{table.headers.map((cell, i) =>
                  <th key={i} scope="col">{inlineMarkup(cell)}</th>
                )}</tr></thead>
                <tbody>{table.body.map((row, rowIndex) =>
                  <tr key={rowIndex}>{row.map((cell, columnIndex) =>
                    <td key={columnIndex}>{inlineMarkup(cell)}</td>
                  )}</tr>
                )}</tbody>
              </table>
            </div>
          );
        }
        const list = lines.length > 0 && lines.every((line) => /^[-*•]\s+/.test(line));
        if (list) {
          return (
            <ul key={`list-${blockIndex}`}>
              {lines.map((line, lineIndex) => (
                <li key={`${blockIndex}-${lineIndex}`}>
                  {inlineMarkup(line.replace(/^[-*•]\s+/, ""))}
                </li>
              ))}
            </ul>
          );
        }
        return (
          <p key={`paragraph-${blockIndex}`}>
            {lines.map((line, lineIndex) => (
              <React.Fragment key={`${blockIndex}-${lineIndex}`}>
                {lineIndex > 0 ? <br /> : null}
                {inlineMarkup(line)}
              </React.Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}
