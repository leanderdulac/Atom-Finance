/** Groups journal rows into "what changed today" without inventing a market story. */

export interface ResearchTodayItem {
  id: string;
  created_at: string;
  status: string;
  hypothesis: string;
  model: string;
  data_source: string;
  assessment: string | null;
}

export interface ResearchTodaySplit {
  todays: ResearchTodayItem[];
  latest: ResearchTodayItem | null;
}

export function splitResearchToday(items: ResearchTodayItem[], now = new Date()): ResearchTodaySplit {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dated = items
    .map((item) => ({ item, time: new Date(item.created_at).getTime() }))
    .filter((row) => Number.isFinite(row.time))
    .sort((a, b) => b.time - a.time);
  return {
    todays: dated.filter((row) => row.time >= start).map((row) => row.item),
    latest: dated[0]?.item ?? null,
  };
}
