# Brag-Brag: what it must do

A public directory of lawyers and firms on Indian deals, built from legal news.
Readers find people, see what they worked on, and compare firms. A missed name
is acceptable; a wrong attribution is not.

## Flows and acceptance criteria
1. Search by name, firm or client.
2. Typing filter words (school, role, practice, deal type, firm, period) offers
   to turn them into filters; Enter applies them. Other words stay a text search.
3. Ready-made views apply a set of filters in one click.
4. Only practice area, role and firms show by default; the rest sit under
   "More filters", which opens itself when one of them is on.
5. Active filters show above the list and can each be removed.
6. A profile shows frequent teammates and other firms on the same deals.
7. Two firms can be compared side by side; partial data shows its coverage.
8. A client map lists clients, and for each the firms and partners on its deals,
   separating firms known to have acted for it from others on the deal.
9. Filters, view and choices survive a reload.
10. A Market intel view shows, for a chosen period: deal flow by type and size,
    each larger firm's work mix and share of large deals, firms most often on
    the same deals, team shape, law schools by firm and confirmed moves.
11. Market intel says it reflects reported deals, not market share, and shows
    no percentage resting on fewer than 5 deals.
12. "Works most with" can be shown as a list or as a graph of shared deals.
13. Merging two entries keeps every deal and detail of both, and the other name
    is remembered so later scrapes fold into the same profile.
14. Firm websites (SAM, Khaitan, AZB, Trilegal) add lawyers not yet named in news and
    fill a missing title, law school or profile link. They never replace a value
    already held; differing titles, firms and possible duplicates are listed for
    review; pairs reviewed as different people are not listed again. Lawyers known only from a website say so and are left out of the
    deal analytics. Trilegal is read at the owner's decision although
    its terms forbid scraping; no bot check is ever bypassed.

## Out of scope for now
Leaderboard. Ranking anyone's ability.
