import React from "react";

function cx(...items: Array<string | null | undefined | false>) {
  return items.filter(Boolean).join(" ");
}

type DivProps = React.HTMLAttributes<HTMLDivElement>;

export function FrontendShellRoot(props: DivProps) {
  const { className, children, ...rest } = props;
  return (
    <div
      {...rest}
      className={cx("efhc-frontend-shell", className)}
    >
      {children}
    </div>
  );
}

export function FrontendShellFrame(props: DivProps) {
  const { className, children, ...rest } = props;
  return (
    <div
      {...rest}
      className={cx("efhc-frontend-frame", className)}
    >
      {children}
    </div>
  );
}

export function FrontendShellMain(props: DivProps) {
  const { className, children, ...rest } = props;
  return (
    <main
      {...rest}
      className={cx("efhc-frontend-main", className)}
    >
      {children}
    </main>
  );
}

export function FrontendCard(
  props: React.PropsWithChildren<{
    title?: string;
    action?: React.ReactNode;
    className?: string;
  }>,
) {
  return (
    <article className={cx("efhc-frontend-card", props.className)}>
      {props.title || props.action ? (
        <div className="efhc-frontend-card_head">
          {props.title ? <h3>{props.title}</h3> : <span />}
          {props.action}
        </div>
      ) : null}
      <div className="efhc-frontend-card_body">
        {props.children}
      </div>
    </article>
  );
}

export function FrontendStatusBlock(props: {
  title: string;
  detail?: string;
  tone?: "info" | "ok" | "warn" | "error";
}) {
  return (
    <div className={`efhc-frontend-status ${props.tone || "info"}`}>
      <strong>{props.title}</strong>
      {props.detail ? <span>{props.detail}</span> : null}
    </div>
  );
}
