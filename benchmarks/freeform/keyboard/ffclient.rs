// Build inside the pinned Freefall client's Linux backend module.
pub async fn offline_keyboard()->anyhow::Result<()>{
    use std::io::{self,BufRead};
    anyhow::ensure!(std::path::Path::new("/run/.containerenv").exists());
    anyhow::ensure!(std::env::var("DISPLAY")?==":91");
    anyhow::ensure!(std::fs::read_dir("/sys/class/net")?.count()==1);
    let monitor=super::capture::Monitor::detect(super::capture::Compositor::X11).await?;
    let (mut linux,_capture)=Linux::new(monitor,None,false);
    for line in io::stdin().lock().lines() {
        let keys:Vec<String>=serde_json::from_str(&line?)?;
        anyhow::ensure!(keys.len()<=64);
        for key in keys {
            let mut chord:Vec<_>=key.to_lowercase().split('+').map(str::to_string).collect();
            let last=chord.pop().unwrap();
            linux.press(&last,&chord).await?;
            tokio::time::sleep(std::time::Duration::from_millis(22)).await;
        }
        println!("ok");
    }
    Ok(())
}
