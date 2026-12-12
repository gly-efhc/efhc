import { useMutation } from "@tanstack/react-query";

import { openDirectDeposit } from "../services/directDeposit.service";

export function useDirectDepositOpen() {
  return useMutation({
    mutationFn: openDirectDeposit,
  });
}
