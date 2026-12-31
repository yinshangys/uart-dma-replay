"""Offline sizing tab. Exercise the embedded script when Node is available."""
import json
import re
import shutil
import subprocess
import unittest

from bench.sizing_panel import panel
import sizing


class SizingPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = panel()

    def test_embeddable(self):
        self.assertTrue(self.html.startswith("<style>"))
        self.assertEqual(self.html.count('<section id="budget">'), 1)
        self.assertEqual(self.html.count("<option "), 18)
        self.assertIn('selected>1,000,000 Bd · 负载 736', self.html)
        self.assertNotRegex(self.html, r"<(?:html|body|head|link)\b|https?://|fetch\(")
        ids = re.findall(r' id="([^"]+)"', self.html)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(i.startswith("bp-") or i == "budget" for i in ids))

    @unittest.skipUnless(shutil.which("node"), "Node optional for JS comparison")
    def test_all_presets_and_boundaries(self):
        script = self.html.split("<script>")[1].split("</script>")[0]
        ids = re.findall(r' id="(bp-[^"]+)"', self.html)
        harness = r"""
const nodes = {};
for (const id of IDS) nodes['#'+id] = {style:{}, dataset:{},
  set value(x){this.v=String(x)},get value(){return this.v},
  addEventListener(ev,fn){this[ev]=fn}};
const get = k=>nodes['#bp-'+k];
const document={getElementById:()=>({querySelector:k=>nodes[k]})};
get('case').value=17;
""".replace("IDS", json.dumps(ids))
        exercise = r"""
const saved=[];
function record(){
  const fields={};
  for (const [key,el] of Object.entries(nodes))
    if (el.input && el.value!=='') fields[key.slice(4)]=el.value;
  saved.push([fields,get('dma').textContent,get('fifo').textContent]);
}
const initial=get('storage').textContent;
for(let i=0;i<18;i++) {get('case').value=i; get('case').change(); record();}
function test(values){
  get('reset').click();
  for(const [k,v] of Object.entries(values)) {get(k).value=v; get(k).input();}
  record();
}
for(const irq_us of ['639.899999999','639.9','639.900000001','400000'])
  test({margin_pct:'0',copy_us:'0.1',irq_us});
test({ring:200,margin_pct:'17.5'});
test({baud:1000000000,block_us:1000000000});
test({irq_us:0,block_us:654720,release_us:0,margin_pct:0});
const top=get('storage').textContent;
test({irq_us:0,block_us:654721,release_us:0,margin_pct:0});
const over=get('storage').textContent;
test({consumer_bps:99999});
const overload=get('state').textContent;
get('ring').value=127;get('ring').input();
console.log(JSON.stringify([initial,saved,overload,get('fifo').textContent,top,over]));
"""
        result = subprocess.run(["node", "-"], input=harness + script + exercise,
                                capture_output=True, encoding="utf8", check=True, timeout=10)
        storage, samples, overloaded, invalid, top, over = json.loads(result.stdout)
        self.assertIn("1024 B", storage)
        self.assertIn("2048 B", storage)
        self.assertIn("持续过载", overloaded)
        self.assertEqual(invalid, "—")
        self.assertIn("131072 B", top)
        self.assertIn("UDR3 最多 65536 槽", over)
        self.assertEqual(len(samples), 27)
        for args, dma, fifo in samples:
            with self.subTest(**args):
                p = sizing.estimate(**args)
                for key, value in (("ring_suggested", dma), ("fifo_suggested", fifo)):
                    self.assertEqual(value, "—" if p[key] is None else f"{p[key]} B")
