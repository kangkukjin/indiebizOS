# IBL 조합 — 같은 글자·같은 기록·그룹 대표

[IBL 조합 본편](ibl_composition.md)에 이어, 이름과 ID가 "같다"는 기준을 정해 묶고 고르는 법이다.
문법 전문: `data/common_prompts/fragments/12_ibl_only.md`.

## 문자열 동등성과 레코드 조회 키를 구별하기

문자열 `==`와 `unique`는 NFC/NFD를 같은 값으로 보지만, 레코드의
`get/has/[]`·`from_entries`·`**`는 **원문 키**를 보존하고 그대로 조회한다.
`"부산" == "부산"`이어도 `get({부산:1},"부산",0)`은 0이다.
`==`·`unique`는 대소문자·공백·숫자 표기도 관측 동등성으로 합칠 수 있다.
`groupby`의 그룹 키, `join/dedup`의 관계 키는 각 액션 계약을 확인한다.
업무 이름을 그대로 레코드 색인으로 쓰면 집계는 맞아도 근거 목록이 갈라질 수 있다.

업무에서 NFC/NFD만 합쳐야 한다면 원문별 별칭을 공통 번호로 연결하고,
양쪽 자료의 집계·조인·근거 색인에 같은 번호를 사용한다. 표시 이름과 파일 path는 원문을 남긴다.
아래 지역 함수는 같은 실행 안의 대응표다. 빈 입력은 빈 대응표이며,
대소문자·공백·문자열 숫자 코드는 서로 다르다. 번호는 입력 순서에 따르므로 실행 사이의 영속 ID로 쓰지 않는다.

<!-- example:record_key_aliases -->
```ibl
#!ibl edition=2
[def:같은표기]($a,$b) { return len($a)==len($b) and contains($a,$b,true) }
[def:키색인]($names) {
  $spellings=keys(reduce($names,{},($acc,$name)=>{**$acc,**from_entries([[$name,true]])}))
  $names=reduce($spellings,[],($acc,$name)=>any(map($acc,($key)=>[fn:같은표기]{a:$key,b:$name})) ? $acc : $acc+[$name])
  $indexed=enumerate($names)
  return {names:$names,aliases:from_entries(map($spellings,($name)=>[$name,filter($indexed,($pair)=>[fn:같은표기]{a:$pair[1],b:$name})[0][0]]))}
}
$색인=[fn:키색인]{names:["부산","부산","A","a"]}
return {names:$색인.names,aliases:$색인.aliases}
```

`같은표기`는 NFC 길이와 대소문자를 구별하는 부분 일치를 함께 검사하여 NFC/NFD만 합친다.
두 부산 표기는 번호 0, A와 a는 각각 1과 2다. 입력 전체에서 한 번 대응표를 만들고
행 처리에서는 `get($색인.aliases,$원문)`으로 조회한다. 등록하지 않은 원문을 0으로 대체하지 않는다.
복합 번호를 레코드 키로 쓸 때는 `json([$sku_key,$warehouse_key])`처럼 경계를 보존한다.
이 예제의 대응표 작성은 고유 표기×고유 이름을 비교하므로 고유 이름이 많은 자료는
실행 예산·시간을 확인한다. 각 행마다 전체 전표를 다시 검색하는 방법으로 바꾸지 않는다.

## 평면 기록의 내용 동일성과 정확한 ID로 묶기

같은 실행·과금 ID의 중복과 충돌을 가를 때 먼저 업무의 동일성 기준을 정한다.
`json(레코드)`의 문자열만 비교하면 필드 순서가 다른 같은 기록도 충돌이 된다.
반대로 `unique`·관계 키의 동등성은 원문 대소문자·숫자 표기를 합칠 수 있으므로
정확한 ID나 원문 내용의 동일성을 대신하지 않는다.

아래 비교는 **값이 문자열·숫자·불리언·null인 평면 레코드**용이다. 필드 순서는 무시하고,
필드 이름·문자열 원문·타입·부재와 null은 구분한다. JSON 스칼라 표현을 레코드 키로 조회하므로
문자열 동등 비교의 정규화를 적용하지 않는다. 중첩 객체의 일반 정규화 함수로 쓰지 않는다.

<!-- example:flat_record_identity -->
```ibl
#!ibl edition=2
[def:평면기록같음]($a,$b) {
  return len(keys($a))==len(keys($b)) and reduce(keys($a),true,($same,$key)=>$same and has($b,$key) and has(from_entries([[json($a[$key]),true]]),json($b[$key])))
}
return [fn:평면기록같음]{a:{id:"A",tokens:3},b:{tokens:3,id:"A"}}
```

정확한 문자열 ID로 반복 조회할 때는 레코드의 원문 키 계약으로 한 번 묶는다.
아래 예제는 `A`와 `a`를 분리하고, 같은 ID의 행은 버리지 않고 입력 순서대로 모두 보존한다.
필요한 집계·충돌 판정을 각 묶음에서 수행하면 항목마다 전체 목록을 다시 필터하지 않아도 된다.
레코드는 불변이므로 누적도 복사 비용이 있다. 큰 입력에서 단계·시간을 측정하며 무조건 빠르다고 단정하지 않는다.

<!-- example:exact_key_groups -->
```ibl
#!ibl edition=2
[def:원문ID로묶기]($rows) {
  $index={}
  [repeat:len($rows)] {
    $row=$rows[$i];$key=$row.id
    $index={**$index,**from_entries([[$key,get($index,$key,[])+[$row]]])}
  }
  return $index
}
return [fn:원문ID로묶기]{rows:[{id:"A",n:1},{id:"a",n:2},{id:"A",n:3}]}
```

## 그룹마다 가장 좋은 후보 하나를 고르기

각 대상의 `each` 안에서 후보 전체를 다시 `filter`하면 대상 수×후보 수만큼 훑는다.
비교 규칙이 같다면 전체를 한 번 정렬하고 `dedup`의 첫 행 유지 계약으로 그룹별 대표를 고른다.
아래는 비용→날짜→ID의 순서를 보존한다. 동률 기준을 모두 적어 입력 순서에 기대지 않는다.

<!-- example:group_best -->
```ibl
#!ibl edition=2
$후보=[{group:"a",cost:20,days:2,id:"x"},{group:"a",cost:10,days:3,id:"y"},{group:"b",cost:10,days:1,id:"z"}]
$대표=$후보 >> [table:sort]{by:["cost","days","id"]} >> [table:dedup]{by:"group"}
$색인=from_entries(map($대표.items,($r)=>[$r.group,$r]))
return map(["a","b","c"],($key)=>{group:$key,choice:get($색인,$key,null)})
```

`c`처럼 후보가 없는 대상도 원래 대상 목록에서 복원한다. `dedup`은 키의 공백·대소문자를
정규화하므로 원문을 구별해야 하는 식별자는 그 동등성 계약부터 확인한다. 입력의 선택 필드는
`get($행,"price",null)`처럼 명시적으로 읽고 누락을 분류한다. 파일 재독 일치는 원자료와의
독립 대조를 대신하지 않는다. 조건 변경에는 같은 원자료의 `reuse:{run_id:...}` 읽기 영수증을
사용할 수 있으며, 재사용·변경 감지 내역을 확인한다.
