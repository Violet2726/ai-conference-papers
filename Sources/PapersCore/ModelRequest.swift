import Foundation

/// The Web service versions a profile and its encrypted secret together.
/// A transient probe must never opt the caller into saving a credential.
public struct ModelProfile: Encodable, Sendable {
    let id, model, base_url: String
    let reasoning, legacy_max_tokens, json_mode: Bool

    public init(id: String, model: String, baseURL: String, reasoning: Bool, legacy: Bool, json: Bool) {
        self.id = id
        self.model = model
        self.base_url = baseURL
        self.reasoning = reasoning
        self.legacy_max_tokens = legacy
        self.json_mode = json
    }

    public struct Update: Encodable, Sendable {
        let id, label: String
        let action = "save"
        let version: Int
        let profile: ModelProfile
        let store, is_default: Bool
        let key: String?
    }

    public func save(label: String, version: Int, store: Bool, preferred: Bool, key: String?) -> Update {
        Update(id: id, label: label, version: version, profile: self, store: store, is_default: preferred,
               key: store && key?.isEmpty == false ? key : nil)
    }

    public struct Probe: Encodable, Sendable {
        let profile: ModelProfile
        let version: Int
        let key: String?
    }

    public func probe(version: Int, key: String) -> Probe {
        Probe(profile: self, version: version, key: key.isEmpty ? nil : key)
    }
}

public extension CloudModel {
    enum Operation: String, Encodable, Sendable { case clear, delete, preferred = "default" }

    struct Change: Encodable, Sendable {
        let id: String
        let version: Int
        let action: Operation
    }

    func request(_ action: Operation) -> Change {
        Change(id: id, version: version, action: action)
    }
}
