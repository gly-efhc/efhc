import React from "react";

export interface FieldFeedbackProps {
  id: string;
  hint: string;
  error?: string | null;
  messages: readonly string[];
  errorRole?: "alert" | "status";
  exchangeLimit?: boolean;
}

export function FieldFeedback({id,hint,error,messages,errorRole="alert",exchangeLimit}:FieldFeedbackProps) {
  return (
    <div className="efhc-field-feedback" data-field-feedback={id}>
      {[...new Set([hint,...messages])].map(text => (
        <span key={text} data-field-feedback-measure="" aria-hidden="true">{text}</span>
      ))}
      <span id={id} data-field-feedback-text="" role={error ? errorRole : undefined}
        data-exchange-limit-visible={exchangeLimit ? "true" : undefined}>
        {error ?? hint}
      </span>
    </div>
  );
}
