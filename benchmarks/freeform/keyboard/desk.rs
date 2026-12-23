//! Offline guest-only DeskDive native keyboard test adapter.
use deskdive::desktop::{CaptureRequest,DesktopBackend,Primitive,x11::X11Desktop};
use std::{env,io::{self,BufRead},time::Duration};
use tokio_util::sync::CancellationToken;

#[tokio::main(flavor="current_thread")]
async fn main()->Result<(),Box<dyn std::error::Error>>{
    assert!(std::path::Path::new("/run/.containerenv").exists());
    assert_eq!(env::var("DISPLAY")?,":91");
    assert_eq!(std::fs::read_dir("/sys/class/net")?.count(),1);
    let desk=X11Desktop::new()?;
    for line in io::stdin().lock().lines(){
        let keys:Vec<String>=serde_json::from_str(&line?)?;
        if keys.len()>64 {return Err("invalid request".into())}
        let shot=desk.observe(CaptureRequest::default()).await?;
        for key in keys {
            let chord:Vec<_>=key.split('+').map(str::to_owned).collect();
            desk.apply(shot.observation_id,Primitive::Key{chord},CancellationToken::new()).await?;
            tokio::time::sleep(Duration::from_millis(if key=="F3"{115}else{12})).await;
        }
        println!("ok");
    }
    desk.release_all_inputs().await?;
    Ok(())
}
