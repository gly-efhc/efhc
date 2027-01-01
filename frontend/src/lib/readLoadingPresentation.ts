/**
 * Display-only policy for owner-bound and validated public catalog reads.
 * A query can revalidate without hiding its last confirmed display data.
 * Keep the genuine first-load and explicit next-page/user refresh signals.
 */
type ReadDisplayState = {
  data: unknown;
  dataUpdatedAt: number;
  isPlaceholderData: boolean;
  isFetching: boolean;
  isFetchingNextPage?: boolean;
};

export function hasConfirmedReadData(read: ReadDisplayState): boolean {
  return read.data !== undefined && read.data !== null &&
    Number.isFinite(read.dataUpdatedAt) && read.dataUpdatedAt > 0 &&
    !read.isPlaceholderData;
}

export function showReadLoading(
  read: ReadDisplayState,
  explicitRefresh = false,
): boolean {
  return read.isFetching &&
    (explicitRefresh || read.isFetchingNextPage === true ||
      !hasConfirmedReadData(read));
}
