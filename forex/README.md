# Forex signal logger (Yahoo / Twelve Data)

`fx_signal.py` ফরেক্স candle আনে, SMA ও RSI হিসাব করে এবং একটি CSV ফাইলে সিগন্যাল লগ করে।
দুটি data source সাপোর্ট করে:

| Provider | API key | ডিফল্ট | নোট |
|---|---|---|---|
| `yahoo` | লাগে না | হ্যাঁ | Yahoo Finance chart endpoint, প্রায় লাইভ, unofficial |
| `twelvedata` | `TWELVEDATA_API_KEY` লাগে | না | provider-এর নিজস্ব API, rate limit আছে |

কোনো AI/LLM API ব্যবহার হয় না। শুধু Python standard library লাগে, `pip install` দরকার নেই।

## ব্যবহার

```bash
cd forex

# Yahoo (key লাগে না)
python3 fx_signal.py --provider yahoo --symbol EUR/USD --interval 1h

# Twelve Data
export TWELVEDATA_API_KEY="your_key_here"
python3 fx_signal.py --provider twelvedata --symbol EUR/USD --interval 1h

# আরও বিকল্প
python3 fx_signal.py --symbol GBP/USD --interval 15min --fast 10 --slow 30 -v
python3 fx_signal.py --provider yahoo --interval 1h --range 1mo
```

ফলাফল যায় `forex/data/signals.csv`-তে। প্রতিটি সারিতে `provider` কলাম থাকে। একই provider, symbol, interval ও candle-এর জন্য দুবার লেখা হয় না, তাই cron ঘন ঘন চালালেও ডুপ্লিকেট হবে না।

### Interval-এর নাম

`1min`, `5min`, `15min`, `30min`, `1h`, `1day` উভয় provider-এ কাজ করে। Twelve Data-তে `4h`ও আছে, তবে Yahoo-তে নেই। Yahoo-তে `4h` দিলে স্ক্রিপ্ট exit code `2` দেবে।

### Yahoo-র history দৈর্ঘ্য

ডিফল্ট: `1min`→5d, `5min`/`15min`/`30min`→1mo, `1h`→6mo, `1day`→2y। `--range` দিয়ে বদলানো যায়। Yahoo ১ মিনিটের ডেটা সাধারণত মাত্র কয়েক দিন রাখে।

## সিগন্যাল নিয়ম

| শর্ত | সিগন্যাল |
|---|---|
| SMA(fast) > SMA(slow) এবং RSI < 70 | BUY |
| SMA(fast) < SMA(slow) এবং RSI > 30 | SELL |
| অন্যথায় | HOLD |

এটি শেখার ও পরীক্ষার জন্য সরল নিয়ম। এটি আর্থিক পরামর্শ নয়। বাস্তব ট্রেডিংয়ের আগে backtest ও ঝুঁকি ব্যবস্থাপনা করুন।

## Cron

Twelve Data-র key crontab-এ সরাসরি না রেখে আলাদা ফাইলে রাখুন:

```bash
mkdir -p ~/.config
printf 'export TWELVEDATA_API_KEY="your_key_here"\n' > ~/.config/fx_signal.env
chmod 600 ~/.config/fx_signal.env
```

`crontab -e`-তে যোগ করুন (প্রতি ৫ মিনিটে, পথ আপনার অনুযায়ী বদলান):

```cron
# Yahoo
*/5 * * * * cd /home/user/sr-x/forex && /usr/bin/python3 fx_signal.py --provider yahoo --symbol EUR/USD --interval 1h >> data/cron.log 2>&1

# Twelve Data
*/5 * * * * cd /home/user/sr-x/forex && . ~/.config/fx_signal.env && /usr/bin/python3 fx_signal.py --provider twelvedata --symbol EUR/USD --interval 1h >> data/cron.log 2>&1
```

Exit code: `0` সফল, `1` ডেটা/API ত্রুটি, `2` কনফিগারেশন ত্রুটি (যেমন key নেই বা Yahoo-তে অসমর্থিত interval)।

## Hermes-কে দেওয়ার জন্য

এই ফোল্ডারে তিনটি ফাইল আছে: `fx_signal.py`, `test_fx_signal.py`, `README.md`। Hermes-কে বলুন:

> `forex/` ফোল্ডারের `fx_signal.py` চালাও। `--provider yahoo` দিয়ে শুরু করো। প্রতি ৫ মিনিটে cron-এ চালাও। প্রতিবার `forex/data/signals.csv`-এর শেষ সারি দেখাও। কোনো API key কোথাও লিখবে না।

## টেস্ট

```bash
cd forex
python3 -m unittest test_fx_signal -v
```

টেস্টগুলো নেটওয়ার্ক ছাড়াই চলে। Provider-এর উত্তর mock করা হয়।

## সীমাবদ্ধতা

- সর্বশেষ candle এখনো গঠিত হচ্ছে কি না, তা ডিফল্টে বাদ দেওয়া হয়। `--include-forming` দিলে সেটিও নেওয়া হয়, তবে সিগন্যাল বদলাতে পারে।
- Yahoo-র endpoint unofficial। সেটি কখনো কখনো বন্ধ বা বদলাতে পারে। তখন `twelvedata` ব্যবহার করুন।
- Twelve Data-র ফ্রি limit ও endpoint provider-এর পেজ থেকে যাচাই করুন।
- Yahoo ও Twelve Data-র candle সময় একই নয়। একটি CSV-তে দুটি provider মেশালে সেটি মাথায় রাখুন।
