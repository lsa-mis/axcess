import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";

const aiSetup = {
  queryKey: ["ai-plan"],
  queryFn: api.getAiPlan,
  retry: false,
  staleTime: 30_000,
};

/**
 * The desktop AI setup, or undefined when this is not the desktop app.
 *
 * Only the desktop app serves `/api/ai/plan`; anywhere else it answers 404
 * and the AI setup links stay hidden, because a shared server's AI is set up
 * by its administrator.
 */
export function useAiSetup() {
  return useQuery(aiSetup).data;
}

/**
 * Whether AI features are not set up in the desktop app: never, or no longer
 * ("Remove AI features"). False on a shared server, which has no such setup.
 * True until it is known, so what it hides does not appear and go again.
 * Once known it stays known (``isFetched``, not ``isPending``): what it hides
 * asks for the setup again when it appears, and where that answers 404 it hid
 * and appeared without end, asking 500 times a second.
 */
export function useAiRemoved(): boolean {
  const { data, isFetched } = useQuery(aiSetup);
  return !isFetched || data?.current === null;
}
