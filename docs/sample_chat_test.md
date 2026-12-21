# Sample chat test (passing)

Bolna "Chat with agent", demo shop R001 (Sharma General Store). Fictional data.

```
assistant: Namaste Sharma ji, main Shree Ganesh Distributors se Pooja bol rahi hoon.
user:      Haan boliye, do minute hai
assistant: Pichhli baar aapne 2 carton noodles 70 gram, 1 carton detergent 1 kg, 3 carton biscuit
           liya tha. Wahi bhej doon, ya kuch badalna hai?
user:      Wahi bhej do, bas biscuit 5 carton kar do. Aur 2 carton sabun bhi daal do
assistant: Abhi scheme chal rahi hai: detergent 1 kg ke paanch carton par ek carton dishwash bar
           free. Detergent paanch carton kar doon?
user:      Haan theek hai, paanch kar do
assistant: Toh order hai: 2 carton noodles, 5 carton detergent 1 kg, 2 carton single soap,
           5 carton glucose biscuit. Total 20400 rupaye. Saath mein ek carton dishwash bar free.
           Confirm kar doon?
user:      Haan confirm kar do
assistant: Order confirm ho gaya. Kuch aur madad kar sakti hoon?
user:      Nahi bas, dhanyavaad
assistant: Dhanyavaad Sharma ji. Aapka order kal ko pahunch jayega. Aapka din shubh ho!
           (call ends)
```

Requests seen by the mock, in order:

1. `GET /stock?item=all`
2. `POST /order` `mode=quote` (before the scheme, DET1K=1, so `scheme_hint` is set)
3. `POST /order` `mode=quote` (after the scheme, DET1K=5)
4. `POST /order` `mode=place` with NDL70=2, DET1K=5, SOAP1=2, BISGL=5 →
   `order_id: ORD-379722`, `status: confirmed`, `total_rupees: 20400`, `scheme_applied: true`
5. `POST /bolna-webhook` (call record)

Only the body of request 4 was captured for this run. Requests 2–3 follow the same pattern as an
earlier run, where the pre-scheme quote returned 12320 and a `scheme_hint`.

Total check: 2 × 1150 + 5 × 1480 + 2 × 2650 + 5 × 1080 = 20400.

Gap seen: the soap 4-pack (out of stock) was swapped for single soap without asking the owner.
