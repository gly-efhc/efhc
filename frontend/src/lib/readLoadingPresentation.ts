/** Display-only policy: confirmed cached results remain visible while the
 * actual pending read is indicated locally. No timer or request is created. */
type ReadDisplayState = {
  data: unknown;
  dataUpdatedAt: number;
  isPlaceholderData: boolean;
  isFetching: boolean;
};

export function hasConfirmedReadData(read: ReadDisplayState): boolean {
  return read.data !== undefined && read.data !== null &&
    Number.isFinite(read.dataUpdatedAt) && read.dataUpdatedAt > 0 &&
    !read.isPlaceholderData;
}

export function showReadLoading(read: Pick<ReadDisplayState, "isFetching">): boolean {
  return read.isFetching;
}

export function showUnconfirmedReadLoading(read: ReadDisplayState): boolean {
  return showReadLoading(read) && !hasConfirmedReadData(read);
}
