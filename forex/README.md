# Forex signal logger (Twelve Data)

`fx_signal.py` ডেটা আনে, SMA ও RSI হিসাব করে এবং একটি CSV ফাইলে সিগন্যাল লগ করে।
কোনো AI/LLM API ব্যবহার হয় না। শুধু Python standard library লাগে, কোনো `pip install` দরকার নেই।

## সেটআপ

1. Twelve Data-তে সাইন-আপ করে API key নিন: https://twelvedata.com/register
2. key টি environment variable হিসেবে সেট করুন। কোডে বা Git-এ লিখবেন না:

```bash
export TWELVEDATA_API_KEY="your_key_here"
```

## ব্যবহার

```bash
cd forex
python3 fx_signal.py --symbol EUR/USD --interval 1h
python3 fx_signal.py --symbol GBP/USD --interval 15min --fast 10 --slow 30 -v
```

ফলাফল যায় `forex/data/signals.csv`-তে। একই candle দুবার লেখা হয় না, তাই cron ঘন ঘন চালালেও ডুপ্লিকেট হবে না।

## সিগন্যাল নিয়ম

| শর্ত | সিগন্যাল |
|---|---|
| SMA(fast) > SMA(slow) এবং RSI < 70 | BUY |
| SMA(fast) < SMA(slow) এবং RSI > 30 | SELL |
| অন্যথায় | HOLD |

এটি শেখার ও পরীক্ষার উদ্দেশ্যে সরল নিয়ম। এটি আর্থিক পরামর্শ নয়। বাস্তব ট্রেডিংয়ের আগে backtest ও ঝুঁকি ব্যবস্থাপনা করুন।

## Cron

Key-টি crontab-এ সরাসরি না রেখে আলাদা ফাইলে রাখুন:

```bash
mkdir -p ~/.config
printf 'export TWELVEDATA_API_KEY="your_key_here"\n' > ~/.config/fx_signal.env
chmod 600 ~/.config/fx_signal.env
```

তারপর `crontab -e`-তে যোগ করুন (প্রতি ৫ মিনিটে, পথ আপনার অনুযায়ী বদলান):

```cron
*/5 * * * * cd /home/user/sr-x/forex && . ~/.config/fx_signal.env && /usr/bin/python3 fx_signal.py --symbol EUR/USD --interval 1h >> data/cron.log 2>&1
```

Exit code: `0` সফল, `1` ডেটা/API ত্রুটি, `2` কনফিগারেশন ত্রুটি (যেমন key নেই)।

## টেস্ট

```bash
cd forex
python3 -m unittest test_fx_signal -v
```

টেস্টগুলো নেটওয়ার্ক ছাড়াই চলে।

## সীমাবদ্ধতা

- সর্বশেষ candle এখনো গঠিত হচ্ছে কি না, এটি ডিফল্টে বাদ দেওয়া হয়। পুরোনো candle-এর সিগন্যাল চাইলে `--include-forming` ব্যবহার করুন, তবে সেটি বদলাতে পারে।
- ফ্রি plan-এ API rate limit আছে। cron-এর ব্যবধান সেই অনুযায়ী রাখুন।
- Twelve Data-র endpoint ও ফ্রি সীমা provider-এর পেজ থেকে যাচাই করে নিন।
