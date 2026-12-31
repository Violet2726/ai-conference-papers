import SwiftUI
import PapersCore

extension String {
    /// The SDK keeps the original topic path in search URLs and exports.
    var facetLabel: String {
        self == "__unknown__" ? "未标注" : replacingOccurrences(of: "->", with: " › ")
    }
}

struct FacetPicker: View {
    let title: String
    let facet: Facet
    let query: Query
    @Binding var choices: [String]
    @Environment(Workspace.self) private var workspace
    @State private var counts: [String: Int]?
    @State private var text = ""
    @State private var issue: String?

    private var options: [String] {
        let counts = counts ?? [:]
        return Set(Array(counts.keys) + choices).filter {
            text.isEmpty || $0.facetLabel.localizedStandardContains(text)
        }.sorted { a, b in
            let l = counts[a, default: 0], r = counts[b, default: 0]
            return l == r ? a < b : l > r
        }
    }

    var body: some View {
        List {
            if !choices.isEmpty { Button("清除所选项") { choices.removeAll() } }
            if let issue {
                ContentUnavailableView("无法读取选项", systemImage: "magnifyingglass", description: Text(issue))
            } else if let counts {
                let rows = options
                if rows.isEmpty { ContentUnavailableView.search(text: text) }
                else {
                    Section {
                        ForEach(rows, id: \.self) { code in
                            let selected = choices.contains(code)
                            Button {
                                if selected { choices.removeAll { $0 == code } }
                                else { choices.append(code) }
                            } label: {
                                HStack {
                                    Text(verbatim: code.facetLabel).foregroundStyle(.primary).multilineTextAlignment(.leading)
                                    Spacer()
                                    Text(counts[code, default: 0].formatted()).monospacedDigit().foregroundStyle(.secondary)
                                    if selected { Image(systemName: "checkmark") }
                                }.padding(.vertical, 3)
                            }
                            .accessibilityAddTraits(selected ? .isSelected : [])
                            .disabled(!selected && choices.count >= 128)
                        }
                    } footer: { Text("数量已应用其他条件。此处选择多项时，符合其中任意一项即可。") }
                }
            } else { ProgressView().frame(maxWidth: .infinity) }
        }
        .navigationTitle(title)
        .searchable(text: $text, prompt: "筛选选项")
        .task {
            guard counts == nil else { return }
            do { counts = try await workspace.catalog.counts(for: facet, in: query) }
            catch { if !Task.isCancelled { issue = error.localizedDescription } }
        }
    }
}

struct EditionPicker: View {
    let info: CatalogInfo
    @Binding var choices: [String]
    @Environment(Workspace.self) private var workspace

    var body: some View {
        let downloaded = workspace.downloads.editions
        let years = Set(info.editions.map(\.year)).sorted(by: >)
        List {
            Section {
                Button {
                    choices.removeAll()
                } label: {
                    HStack {
                        Text("不限届次").foregroundStyle(.primary)
                        Spacer()
                        if choices.isEmpty { Image(systemName: "checkmark") }
                    }
                }.accessibilityAddTraits(choices.isEmpty ? .isSelected : [])
                if !downloaded.isEmpty && downloaded.count < info.editions.count {
                    Button("选择全部已下载届次") { choices = downloaded.sorted() }
                }
            } footer: {
                Text("可以跨年选择不同会议，例如只检索 ACL 2023 和 NeurIPS 2025。")
            }
            ForEach(years, id: \.self) { year in
                Section(String(year)) {
                    ForEach(info.editions.filter { $0.year == year }) { edition in
                        let selected = choices.contains(edition.key)
                        Button {
                            if selected { choices.removeAll { $0 == edition.key } }
                            else { choices.append(edition.key) }
                        } label: {
                            HStack {
                                Text(edition.venue).foregroundStyle(.primary)
                                if downloaded.contains(edition.key) {
                                    Image(systemName: "arrow.down.circle.fill")
                                        .font(.footnote).foregroundStyle(.secondary).accessibilityLabel("已下载")
                                }
                                Spacer()
                                Text(edition.records.formatted()).foregroundStyle(.secondary).monospacedDigit()
                                Image(systemName: "checkmark").opacity(selected ? 1 : 0).accessibilityHidden(true)
                            }
                        }
                        .accessibilityIdentifier("scope-" + edition.key)
                        .accessibilityAddTraits(selected ? .isSelected : [])
                    }
                }
            }
        }
        .navigationTitle(choices.isEmpty ? "指定届次" : "已选 \(choices.count) 届")
        .navigationBarTitleDisplayMode(.inline)
    }
}
