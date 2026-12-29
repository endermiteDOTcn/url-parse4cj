package dual_consumer

import requires_port.required
import url_parse.*

main(): Int64 {
    expect(!required("80", "http"), "direct default port")
    expect(required("8080", "http"), "direct nondefault port")
    expect(!required(Float64.NaN, "http"), "direct NaN port")
    let url = parse("../users?id=42", "https://api.example.com/v1/items", parseQuery: true)
    expect(url.href == "https://api.example.com/users?id=42", "relative URL")
    expect(url.query["id"] == Some("42"), "parsed query")
    url.set("port", 443)
    expect(url.port == "", "transitive default port")
    url.set("port", 8443).set("query", Query([("q", "仓颉"), ("emoji", "😀")]))
    expect(url.href == "https://api.example.com:8443/users?q=%E4%BB%93%E9%A2%89&emoji=%F0%9F%98%80", "Unicode query")
    let typed = url.set("query", "token=123", {query: String => query})
    expect(typed.query == "token=123", "typed query callback")
    println("Dual dependency consumer: 8 checks passed")
    return 0
}

func expect(value: Bool, label: String): Unit {
    if (!value) {
        throw Exception(label)
    }
}
