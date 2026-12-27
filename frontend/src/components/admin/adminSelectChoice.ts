type AdminSelectOption = { value: string; disabled: boolean };
export type AdminSelectChange = { target: { value: string } };

// Match select change semantics: only a different, enabled, known value.
export function commitAdminSelectChoice(
  options: readonly AdminSelectOption[],
  current: string,
  next: string,
  disabled: boolean,
  onChange: (event: AdminSelectChange) => void,
): boolean {
  if (disabled || next === current || !options.some(option => option.value === next && !option.disabled)) return false;
  onChange({ target: { value: next } });
  return true;
}
