import { QueryClient } from "@tanstack/react-query";

/** 全局查询缓存：窗口重新聚焦不重拉，30 秒内复用。 */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 30_000,
    },
  },
});
