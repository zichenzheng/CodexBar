from pathlib import Path
p=Path('Tests/CodexBarTests/CostUsageForkBaselineReuseTests.swift')
s=p.read_text()
marker='            return try (child, #require(cache.codexScanCatchUpPending as Bool?), report)'
assert s.count(marker)==1
s=s.replace(marker,'''            if cache.files.keys.contains(where: { $0.contains("rollout-sibling") }) {
                let total = cache.days[self.dayKey]?["gpt-5.4"]?.first ?? -1
                let kept = cache.codexPreviousReport?.data.first?.totalTokens ?? -1
                var detail: [String] = []
                for (path, file) in cache.files.sorted(by: { $0.key < $1.key }) {
                    let name = URL(fileURLWithPath: path).lastPathComponent
                    let input = file.days[self.dayKey]?["gpt-5.4"]?.first ?? -1
                    let rows = file.codexRows?.reduce(0) { $0 + $1.input } ?? -1
                    let inherited = file.codexForkAccountingState?.inheritedTotals?.input ?? -1
                    let mark = file.hasPartialCodexParent ? "prefix" : (file.forkBaselineDependencyKey == nil ? "nil" : "key")
                    let pos = file.parsedBytes ?? -1
                    detail.append("\\(name)=\\(input)/\\(rows)/\\(inherited)/\\(mark)/\\(pos)/\\(file.size)")
                }
                print("FIXTURE", self.env.cacheRoot.lastPathComponent, pass, slice, report.summary?.totalTokens ?? -1, total, kept, cache.codexScanCatchUpPending == true, detail.joined(separator: " "))
            }
'''+marker)
s=s.replace('for late in [false, true] {','for late in [true] where !archiveCopy && archiveSibling {')
p.write_text(s)
