import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { apiRequest } from "../lib/api";
import { pageEntryOptions } from "../lib/queryClient";

export const usernameResponse = z.object({
  global_id: z.string().regex(/^\d{10}$/),
  username: z.string().nullable(),
  first_name: z.string().nullish(),
  last_name: z.string().nullish(),
  telegram_username: z.string().nullish(),
});

export function useProfileNameFields(owner: string | null, enabled = true) {
  return useQuery({
    queryKey: ["profile", owner, "username"] as const,
    ...pageEntryOptions(Boolean(owner) && enabled),
    queryFn: async ({ signal }) => {
      const result = usernameResponse.parse(await apiRequest<unknown>("/profile/avatar/username?include_fields=true", "GET", { signal }));
      if (result.global_id !== owner) throw new Error("PROFILE_OWNER_MISMATCH");
      return result;
    },
  });
}
