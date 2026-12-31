import SwiftUI
import PapersCore

struct FacetPicker: View {
    let title: String
    let facet: Facet
    let query: Query
    @Binding var choices: [String]
    @Environment(Workspace.self) private var workspace
    @State private var counts: [String: Int]?
    @State private var text = ""
    @State private var issue: String?

    private func label(_ value: String) -> String { value == "__unknown__" ? "未标注" : value }

    private var options: [String] {
        let counts = counts ?? [:]
        return Set(Array(counts.keys) + choices).filter {
            text.isEmpty || label($0).localizedStandardContains(text)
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
                                    Text(verbatim: label(code)).foregroundStyle(.primary).multilineTextAlignment(.leading)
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
