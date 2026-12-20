(* Local, trusted code only. Data is never parsed as Wolfram Language source. *)
Begin["IndieBizDriver`"];
root = DirectoryName[ExpandFileName[$InputFileName]];
file[name_] := FileNameJoin[{root, name}];
text[x_] := ToString[x, InputForm, PageWidth -> Infinity];
messages = {};
finish[fields_, status_] := Module[{dest = file["result.tmp"], payload},
  payload = Join[<|"version" -> 1, "kernel" -> $Version, "system" -> $SystemID,
                    "messages" -> messages|>, fields];
  If[!StringQ[Quiet[Check[Export[dest, payload, "RawJSON"], $Failed]]],
    If[status == 0, finish[<|"failure" -> "EXPORT"|>, 2], Exit[3]]];
  If[!StringQ[RenameFile[dest, file["result.json"]]], Exit[3]];
  Exit[status]
];
fail[reason_] := finish[<|"failure" -> reason|>, 2];

signed[s_String] := If[StringStartsQ[s, "-"], -FromDigits[StringDrop[s, 1]], FromDigits[s]];
decode[a_Association] := If[KeyExistsQ[a, "$number"],
  With[{v = signed[a["digits"]]},
    Switch[a["$number"],
      "integer", v, "rational", v/FromDigits[a["denominator"]],
      "decimal", N[v 10^(-a["scale"]), a["precision"]], _, fail["DATA"]]],
  Map[decode, a]];
decode[a_List] := Map[decode, a];
decode[x_] := x;
raw = Import[file["data.json"], "RawJSON"];
seconds = Import[file["seconds.json"], "RawJSON"]["seconds"];
If[!AssociationQ[raw] || !IntegerQ[seconds] || seconds < 1, fail["DATA"]];
Global`IBData = decode[raw];
source = Import[file["program.wl"], "Text", CharacterEncoding -> "UTF8"];
If[!StringQ[source] || !TrueQ[SyntaxQ[source]], fail["SYNTAX"]];

Block[{$MessageList = {}, $Context = "Global`", $ContextPath = {"System`", "Global`"}},
  answer = CheckAbort[TimeConstrained[
    Get[file["program.wl"], CharacterEncoding -> "UTF8"], seconds, timedOut], $Aborted];
  messages = text /@ $MessageList;
];
If[answer === timedOut, fail["TIMEOUT"]];
If[answer === $Aborted, fail["ABORTED"]];
If[answer === $Failed || FailureQ[answer], fail["FAILED"]];
If[!AssociationQ[answer] || !KeyExistsQ[answer, "Result"], fail["SHAPE"]];
result = answer["Result"];
If[result === $Aborted, fail["ABORTED"]];
If[result === $Failed || FailureQ[result] || result === Null, fail["FAILED"]];
rows = Lookup[answer, "Rows", {}];
checks = Lookup[answer, "Checks", {}];
unit = Lookup[answer, "Unit", ""];
If[!ListQ[rows] || !AllTrue[rows, AssociationQ] || !ListQ[checks] || !StringQ[unit],
   fail["SHAPE"]];
If[!AllTrue[checks, BooleanQ], AppendTo[messages, "NonBooleanCheck"]];
checks = TrueQ /@ checks;
conditions = Cases[{result}, ConditionalExpression[_, c_] :> c, Infinity];
If[KeyExistsQ[answer, "Conditions"], AppendTo[conditions, answer["Conditions"]]];
state = Which[
  !FreeQ[result, _Reduce | _Solve | _Resolve | _FindInstance | _Integrate |
                 _DSolve | _NSolve | _NDSolve | _Minimize | _Maximize |
                 _Failure | $Failed | $Aborted | Indeterminate | _DirectedInfinity],
       "unevaluated",
  Length[conditions] > 0, "conditional",
  True, "evaluated"];
approx = If[NumericQ[result], Quiet[Check[N[result, MachinePrecision], Null]], Null];
If[!MatchQ[approx, _Real | _Integer], approx = Null];
wxf = Quiet[Check[
  StringQ[Export[file["result.wxf"], result, "WXF"]] &&
    SameQ[Import[file["result.wxf"], "WXF"], result], False]];
plot = "none";
If[KeyExistsQ[answer, "Plot"],
  plot = If[StringQ[Quiet[Check[Export[file["plot.png"], answer["Plot"], "PNG"], $Failed]]],
            "ready", "failed"]];
rowCount = Length[rows];
If[rowCount > 0,
  If[!StringQ[Quiet[Check[Export[file["rows.json"], rows, "RawJSON"], $Failed]]], fail["EXPORT"]];
  If[FileByteCount[file["rows.json"]] > 262144, rows = Take[rows, UpTo[3]];
    If[ByteCount[rows] > 65536, rows = {}]]];
finish[<|"state" -> state, "exact" -> text[result], "approx" -> approx,
         "conditions" -> If[conditions === {}, "", text[conditions]], "unit" -> unit,
         "items" -> rows, "rowCount" -> rowCount, "checks" -> checks,
         "plot" -> plot, "wxf" -> TrueQ[wxf]|>, 0];
End[];
