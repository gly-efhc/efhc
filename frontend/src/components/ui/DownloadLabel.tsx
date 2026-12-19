import React from "react";

export function DownloadLabel({ format }: { format: "CSV" | "XLSX" }) {
  return (
    <>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24"
        fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4" />
      </svg>
      {format}
    </>
  );
}
