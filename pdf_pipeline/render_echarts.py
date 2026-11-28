"""Turn a graph JSON export into a self-contained ECharts HTML file."""

import argparse
import json
from math import sqrt
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import networkx as nx

ECHARTS_URL = "https://cdn.jsdelivr.net/npm/echarts@5.6.0/dist/echarts.min.js"
PALETTE = (
    "#2563eb", "#c2410c", "#0f766e", "#9333ea", "#be185d", "#0369a1",
    "#5b21b6", "#9f1239", "#15803d", "#a16207", "#4338ca", "#475569", "#6b4f3b",
)
TYPE_LABELS = {
    "Concept": "概念", "Therapy": "疗法", "Technique": "技术", "Theory": "理论",
    "Disorder": "障碍", "Symptom": "症状", "Cognition": "认知", "Behavior": "行为",
    "Outcome": "结局", "Research": "研究", "Study": "研究项目", "Emotion": "情绪",
    "Medication": "药物", "Person": "人物",
}

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>知识图谱</title>
<style>
*{box-sizing:border-box}
body{margin:0;height:100vh;display:flex;flex-direction:column;background:#f8fafc;color:#17263c;
     font:15px system-ui,sans-serif}
header{padding:16px 24px 12px;background:white;border-bottom:1px solid #dbe4ed}
h1{font-size:22px;margin:0 0 5px}
p{margin:0;color:#465970;font-size:14px}
#legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:10px;font-size:13px}
#legend span::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;
                     margin-right:6px;background:var(--color)}
#chart{flex:1;min-height:0}
</style>
</head>
<body>
<header>
  <h1>知识图谱</h1>
  <p id="instructions"></p>
  <div id="legend" aria-label="实体类型"></div>
</header>
<div id="chart" aria-label="交互式知识图谱"></div>
<script>__ECHARTS_RUNTIME__</script>
<script>
(() => {
  const {nodes, edges, categories} = __GRAPH_DATA__;
  document.getElementById('instructions').textContent =
    `${nodes.length} 个实体 · ${edges.length} 条关系。滚轮缩放，拖动画布，点击节点查看邻接关系。`;
  const legend = document.getElementById('legend');
  for (const category of categories) {
    const item = document.createElement('span');
    item.style.setProperty('--color', category.itemStyle.color);
    item.textContent = `${category.name} · ${category.count}`;
    legend.appendChild(item);
  }
  const chart = echarts.init(document.getElementById('chart'), null, {renderer: 'canvas'});
  chart.setOption({
    animation: false,
    tooltip: {renderMode: 'richText', formatter: item => item.name},
    series: [{
      type: 'graph',
      // Force-directed coordinates are computed by Python before this page loads.
      layout: 'none',
      data: nodes,
      links: edges,
      categories,
      roam: true,
      scaleLimit: {min: 0.5, max: 20},
      nodeScaleRatio: 0.65,
      selectedMode: 'multiple',
      label: {show: false},
      select: {itemStyle: {borderWidth: 2, borderColor: '#0f172a', opacity: 1}},
      emphasis: {focus: 'none', label: {show: true, position: 'top'}},
      lineStyle: {color: '#7890aa', width: 0.7, opacity: 0.32}
    }]
  });
  const neighbors = nodes.map(() => new Set());
  const adjacentEdges = nodes.map(() => new Set());
  for (const [index, edge] of edges.entries()) {
    neighbors[edge.source].add(edge.target);
    neighbors[edge.target].add(edge.source);
    adjacentEdges[edge.source].add(index);
    adjacentEdges[edge.target].add(index);
  }
  let selected = [], links = [], active = null;
  function focus(index) {
    if (selected.length) chart.dispatchAction({type:'unselect', seriesIndex:0, dataIndex:selected});
    if (links.length) chart.dispatchAction({type:'downplay', seriesIndex:0, dataType:'edge', dataIndex:links});
    active = index;
    selected = index === null ? [] : [index, ...[...neighbors[index]].filter(i => i !== index)];
    links = index === null ? [] : [...adjacentEdges[index]];
    if (selected.length) chart.dispatchAction({type:'select', seriesIndex:0, dataIndex:selected});
    if (links.length) chart.dispatchAction({type:'highlight', seriesIndex:0, dataType:'edge', dataIndex:links});
  }
  chart.on('click', {seriesType:'graph', dataType:'node'}, item => {
    focus(active === item.dataIndex ? null : item.dataIndex);
  });
  chart.getZr().on('click', event => { if (!event.target) focus(null); });
  new ResizeObserver(() => chart.resize()).observe(chart.getDom());
})();
</script>
</body>
</html>
"""


def force_positions(graph):
    """Lay out each connected component and pack components with whitespace."""
    components = sorted(nx.connected_components(graph), key=lambda ids: (-len(ids), min(ids)))
    row_limit = 1.5 * sqrt(len(graph)) * 20
    x = y = row_height = 0
    positioned = {}
    for component in components:
        members = sorted(component)
        if len(members) == 1:
            points = {members[0]: (0, 0)}
        else:
            subgraph = graph.subgraph(members)
            points = nx.spring_layout(subgraph, seed=42, method="force", iterations=60,
                                      scale=10 * sqrt(len(members)))
        left = min(point[0] for point in points.values())
        top = min(point[1] for point in points.values())
        width = max(point[0] for point in points.values()) - left + 20
        height = max(point[1] for point in points.values()) - top + 20
        if x and x + width > row_limit:
            x, y, row_height = 0, y + row_height, 0
        positioned.update({
            index: (round(float(px - left + x), 2), round(float(py - top + y), 2))
            for index, (px, py) in points.items()
        })
        x += width
        row_height = max(row_height, height)
    return positioned


def convert(document):
    entities = document["entities"]
    facts = document["facts"] if "facts" in document else document["relations"]
    if not entities:
        raise ValueError("the graph has no entities")
    by_id = {entity["id"]: index for index, entity in enumerate(entities)}
    if len(by_id) != len(entities):
        raise ValueError("duplicate entity IDs")
    categories = {}
    graph = nx.Graph()
    graph.add_nodes_from(range(len(entities)))
    edges = []
    for fact in facts:
        source, target = (by_id[fact[key]] for key in ("subject_id", "object_id"))
        graph.add_edge(source, target)
        edges.append({"source": source, "target": target, "name": fact.get("type", "")})
    positions = force_positions(graph)
    nodes = []
    for index, entity in enumerate(entities):
        kind = entity["type"]
        if kind not in categories:
            slot = len(categories)
            color = PALETTE[slot] if slot < len(PALETTE) else f"hsl({slot * 137.508 % 360},55%,42%)"
            categories[kind] = {"index": slot, "name": TYPE_LABELS.get(kind, kind),
                                "count": 0, "itemStyle": {"color": color}}
        category = categories[kind]
        category["count"] += 1
        x, y = positions[index]
        nodes.append({"name": entity["canonical_name"], "id": str(index), "category": category["index"],
                      "x": x, "y": y, "symbolSize": min(19, 4 + 2 * sqrt(graph.degree(index)))})
    return {"nodes": nodes, "edges": edges, "categories": list(categories.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("-o", "--output", type=Path, default=Path("graph-echarts.html"))
    parser.add_argument("--echarts-js", type=Path, help="local ECharts 5 JavaScript file for offline generation")
    args = parser.parse_args()
    if args.output.resolve() == args.graph.resolve() or (
        args.echarts_js and args.output.resolve() == args.echarts_js.resolve()
    ):
        parser.error("output must differ from the input files")
    try:
        if args.echarts_js:
            runtime = args.echarts_js.read_text(encoding="utf-8")
        else:
            with urlopen(ECHARTS_URL, timeout=30) as response:
                runtime = response.read().decode("utf-8")
        # Escape HTML script terminators in the embedded runtime and untrusted graph data.
        runtime = runtime.replace("</script", r"<\/script")
        graph = convert(json.loads(args.graph.read_bytes()))
        payload = json.dumps(graph, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
        output = PAGE.replace("__GRAPH_DATA__", payload).replace("__ECHARTS_RUNTIME__", runtime, 1)
        args.output.write_text(output, encoding="utf-8")
    except (OSError, URLError, UnicodeError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"render-echarts: {exc}\n")
    print(f"{args.output}: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges")


if __name__ == "__main__":
    main()
