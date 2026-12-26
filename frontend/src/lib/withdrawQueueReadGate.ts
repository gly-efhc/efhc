// A new full-page read invalidates every older list/pagination response.
export function createWithdrawQueueReadGate() {
  let generation = 0;
  let page: number | null = null;

  return {
    begin() {
      page = null;
      return ++generation;
    },
    isCurrent(token: number) {
      return token === generation;
    },
    beginPage(): number | null {
      if (page !== null) return null;
      page = generation;
      return page;
    },
    isCurrentPage(token: number) {
      return generation === token && page === token;
    },
    finishPage(token: number) {
      if (page === token) page = null;
    },
  };
}
