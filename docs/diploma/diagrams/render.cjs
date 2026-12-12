// NODE_PATH=/path/to/node_modules node render.cjs  (@viz-js/viz 3.32.0)
const fs = require("node:fs");
const {instance} = require("@viz-js/viz");
process.chdir(__dirname);
instance().then(viz => {
  const graphs = fs.readFileSync("models.dot", "utf8").split(/^digraph /m).slice(1);
  for (const graph of graphs) {
    const name = graph.split(" ")[0];
    const source = `digraph ${graph.replace("{", `{
      graph [bgcolor="white", pad=0.25, nodesep=0.35, ranksep=0.45]
      node [shape=box, style="rounded,filled", fontname="DejaVu Sans", fontsize=12,
            fillcolor="#edf6fa", color="#006d77", margin="0.18,0.12"]
      edge [fontname="DejaVu Sans", fontsize=10, color="#345368"]
    `)}`;
    fs.writeFileSync(name + ".svg", viz.renderString(source, {format: "svg"}));
  }
});
