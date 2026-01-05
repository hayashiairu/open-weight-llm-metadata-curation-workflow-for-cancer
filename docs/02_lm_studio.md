<table>
	<thead>
    	<tr>
      		<th style="text-align:center">English</th>
      		<th style="text-align:center"><a href="02_lm_studio_ja.md">日本語</a></th>
    	</tr>
  	</thead>
</table>

# 02_lm_studio.md

## Purpose
- Provide the minimal steps to run local models using LM Studio.

## Pre-check
- You must download **open-weight models** via LM Studio (large file size).
- Ensure the machine meets the required **hardware specs (CPU/GPU, RAM, storage)**.
- Official site:
```
https://lmstudio.ai/
```

## Note
- The UI may change slightly with app version updates.

## APP Setting
- Press `⌘ + ,` to open settings (or click the gear icon at bottom right)
- User Interface Complexity Level → `Power User` or `Developper` → the side bar appears

![LM Studio UI](../images/LMStudio_1.png)

## Downloading models
- Press `⌘ + Shift(⇧) + M` to open the model screen (or click `Discover` in the side bar)
- Search by model name and click download (bottom right)
- Check and manage in `My Models`

![LM Studio UI](../images/LMStudio_2.png)

## Preparing the local host API server
- Click `Developper` in the side bar
- Press `⌘ + L` to open the model loading screen
- Select and load the model
- Turn `Status: Running` on

![LM Studio UI](../images/LMStudio_3.png)

## Navigation
- [Previous](01_setup.md)
- [Next](03_config.md)
