# jq -esf docs/validate-stop.jq STOP.json
def text: type == "string" and test("\\S");
def option:
  type == "object" and keys == ["label", "recommended"]
  and (.label | text) and (.recommended | type == "boolean");

length == 1 and (.[0] |
  type == "object" and
  keys == (["commit","evidence","kind","needs","options","pr_url","stage","summary","version"]
           + (if .kind == "host_request" then ["resource"] else [] end) | sort)
  and .version == 1
  and (.kind | IN("gate","question","blocked","done","screen_request","host_request"))
  and (.stage | IN("plan","refine","fracture","singletonize","loss_check","sequencing",
                   "implementing","testing","staging","review_gate","finalization","complete"))
  and (.summary | text)
  and (.options | type == "array" and all(.[]; option)
       and ([.[] | select(.recommended)] | length <= 1))
  and (.needs | IN("orchestrator","user"))
  and (.evidence | type == "array" and all(.[]; text))
  and (.commit | type == "string" and test("^[0-9a-f]{40}\\z"))
  and (.pr_url | . == null or (type == "string" and test("^https://\\S+\\z")))
  and ((.kind == "done") == (.stage == "complete"))
  and (if .kind == "done" then .needs == "orchestrator" and .options == [] and .pr_url != null
       elif .kind == "screen_request" then .needs == "orchestrator"
       elif .kind == "host_request" then .needs == "orchestrator" and (.resource | text)
       elif .kind == "gate" and .stage == "review_gate" then .needs == "user"
       else true end)
)
